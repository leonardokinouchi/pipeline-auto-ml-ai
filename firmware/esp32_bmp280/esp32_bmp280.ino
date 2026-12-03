#include <WiFi.h>
#include <Wire.h>
#include <MQTT.h>
#include <Adafruit_BMP280.h>
#include <WebServer.h>
#include <Preferences.h>
#include <esp_system.h>
#include <time.h>
#include <sys/time.h>
#include <math.h>
#if __has_include("conic_secrets.h")
#include "conic_secrets.h"
#else
#include "config.example.h"
#endif
#ifndef CONIC_AP_PASSWORD
#define CONIC_AP_PASSWORD "conic2802026"
#endif

WiFiClient network;
MQTTClient mqtt(1024);
Adafruit_BMP280 bmp;
WebServer web(80);
Preferences preferences;
String deviceId, apName, brokerHost, brokerUser, brokerPassword, location;
uint16_t brokerPort;
bool sensorReady = false;
constexpr size_t QUEUE_SIZE = 120;
struct Reading { time_t collected; uint32_t sequence; float temperature; float pressure; };
Reading pending[QUEUE_SIZE];
size_t head = 0, queued = 0;
uint32_t sequence = 0, dropped = 0;
unsigned long lastSample = 0, lastReconnect = 0, lastDiagnostic = 0;
bool clockReady() { return time(nullptr) >= 1700000000; }

bool connectSensor() {
  bool ok = bmp.begin(0x76) || bmp.begin(0x77);
  if (ok) bmp.setSampling(Adafruit_BMP280::MODE_NORMAL,
    Adafruit_BMP280::SAMPLING_X2, Adafruit_BMP280::SAMPLING_X16,
    Adafruit_BMP280::FILTER_X16, Adafruit_BMP280::STANDBY_MS_500);
  return ok;
}
bool authorized() {
  if (web.authenticate("admin", CONIC_AP_PASSWORD)) return true;
  web.requestAuthentication(); return false;
}
String escaped(String s) {
  s.replace("&", "&amp;"); s.replace("<", "&lt;"); s.replace(">", "&gt;");
  s.replace("\"", "&quot;"); s.replace("'", "&#39;"); return s;
}
bool validLocation(const String &s) {
  if (!s.length() || s.length() > 64) return false;
  for (size_t i=0; i<s.length(); ++i) {
    char c=s[i];
    if (!((c>='a' && c<='z') || (c>='A' && c<='Z') || (c>='0' && c<='9') || c=='-' || c=='_')) return false;
  }
  return true;
}
void portal() {
  if (!authorized()) return;
  String html=R"HTML(<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CONIC ESP32</title>
<style>body{font:16px system-ui;max-width:760px;margin:30px auto;padding:16px;background:#101b2d;color:#eef}input,button{font:inherit;padding:10px;margin:6px 0;box-sizing:border-box;width:100%}label{display:block;margin-top:14px}button{cursor:pointer}a{color:#8cf}</style>
<h1>CONIC · Configuração do ESP32</h1><p>Conecte o notebook à rede desta placa. Esta página configura o envio para o Mosquitto no notebook.</p>)HTML";
  html += "<p>Dispositivo: " + escaped(deviceId) + "<br>Sensor BMP280: " + String(sensorReady ? "detectado" : "NÃO detectado: confira fios e alimentação") +
    "<br>Relógio: " + String(clockReady() ? "sincronizado" : "aguardando sincronização") +
    "<br>MQTT: " + String(mqtt.connected() ? "conectado" : "desconectado") +
    "<br>Fila: " + String(queued) + "/120 · descartes: " + String(dropped) + "</p>";
  html += "<form method='post' action='/configure'><label>IP do notebook (broker MQTT)</label><input required name='host' maxlength='128' value='" + escaped(brokerHost) +
    "'><button type='button' onclick=\"document.querySelector('[name=host]').value='" + web.client().remoteIP().toString() + "'\">Usar IP desta conexão: " + web.client().remoteIP().toString() + "</button>" +
    "<label>Porta MQTT</label><input required type='number' min='1' max='65535' name='port' value='" + String(brokerPort) +
    "'><label>Ambiente (letras, números, hífen ou sublinhado)</label><input required name='location' maxlength='64' value='" + escaped(location) +
    "'><label>Usuário MQTT</label><input name='user' maxlength='128' value='" + escaped(brokerUser) +
    "'><label>Senha MQTT (vazio mantém a atual)</label><input type='password' name='password' maxlength='128'><label><input style='width:auto' type='checkbox' name='clear_password' value='1'> Limpar senha MQTT salva</label><button>Salvar configuração</button></form>";
  html += R"HTML(<h2>Horário sem internet</h2><p>Confirme que o relógio do notebook está correto. Sincronize antes de coletar e após reiniciar a placa.</p><button onclick="syncClock()">Sincronizar com o horário do notebook</button><p id="result"></p><a href="/">Atualizar diagnóstico</a><p>Dados são transmitidos em UTC. O painel no notebook exibe Brasília. A fila é temporária e se perde ao desligar.</p><script>async function syncClock(){try{const r=await fetch('/time',{method:'POST',body:new URLSearchParams({epoch:String(Math.floor(Date.now()/1000))})});document.getElementById('result').textContent=await r.text()}catch(e){document.getElementById('result').textContent='Falha na conexão'}}</script></html>)HTML";
  web.sendHeader("Cache-Control", "no-store"); web.send(200,"text/html; charset=utf-8",html);
}
void configure() {
  if (!authorized()) return;
  String host=web.arg("host"), loc=web.arg("location"), portText=web.arg("port");
  long port=portText.toInt();
  bool validPort=portText.length()>0;
  for(size_t i=0;i<portText.length();++i) if(portText[i]<'0'||portText[i]>'9') validPort=false;
  if (!host.length() || host.length()>128 || !validLocation(loc) || !validPort || port<1 || port>65535 || web.arg("user").length()>128 || web.arg("password").length()>128) {
    web.send(400,"text/plain; charset=utf-8","Configuração inválida."); return;
  }
  for(size_t i=0;i<host.length();++i) if(!isalnum((unsigned char)host[i]) && host[i]!='.' && host[i]!='-') {
    web.send(400,"text/plain","Host invalido."); return;
  }
  // Do not relabel queued measurements from a previous physical environment.
  if (loc!=location && queued) { web.send(409,"text/plain; charset=utf-8","Aguarde esvaziar a fila antes de trocar o ambiente."); return; }
  mqtt.disconnect(); brokerHost=host; brokerPort=port; location=loc; brokerUser=web.arg("user");
  if(web.arg("clear_password")=="1") brokerPassword="";
  else if(web.arg("password").length()) brokerPassword=web.arg("password");
  preferences.putString("host",brokerHost); preferences.putUShort("port",brokerPort);
  preferences.putString("location",location); preferences.putString("user",brokerUser); preferences.putString("password",brokerPassword);
  mqtt.begin(brokerHost.c_str(),brokerPort,network);
  web.sendHeader("Location","/"); web.send(303);
}
void syncTime() {
  if (!authorized()) return;
  String value=web.arg("epoch");
  if(value.length()!=10) {web.send(400,"text/plain","Horario invalido");return;}
  for(size_t i=0;i<value.length();++i) if(value[i]<'0'||value[i]>'9') {web.send(400,"text/plain","Horario invalido");return;}
  long long epoch=strtoll(value.c_str(),nullptr,10);
  if(epoch<1700000000LL || epoch>4102444800LL) {web.send(400,"text/plain","Horario fora do intervalo");return;}
  if(clockReady() && llabs(epoch-(long long)time(nullptr))>5 && queued) {
    web.send(409,"text/plain; charset=utf-8","Esvazie a fila antes de corrigir o relógio mais de 5 segundos.");return;
  }
  timeval tv={(time_t)epoch,0}; settimeofday(&tv,nullptr);
  web.send(200,"text/plain; charset=utf-8","Horário sincronizado. Coleta liberada se o sensor estiver conectado.");
}
void setup() {
  Serial.begin(115200); Wire.begin(I2C_SDA,I2C_SCL); sensorReady=connectSensor();
  WiFi.mode(WIFI_AP_STA);
  deviceId="esp32-"+WiFi.macAddress(); deviceId.replace(":","");
  sequence=esp_random(); // Reduce identifier collisions across fast reboots.
  apName="CONIC-ESP32-"+deviceId.substring(deviceId.length()-6);
  if(strlen(CONIC_AP_PASSWORD)<8 || !WiFi.softAP(apName.c_str(),CONIC_AP_PASSWORD)) Serial.println("ERRO ao iniciar ponto de acesso: confira senha (8+ caracteres).");
  preferences.begin("conic",false);
  brokerHost=preferences.getString("host",MQTT_HOST); brokerPort=preferences.getUShort("port",MQTT_PORT);
  brokerUser=preferences.getString("user",MQTT_USERNAME); brokerPassword=preferences.getString("password",MQTT_PASSWORD);
  location=preferences.getString("location",LOCATION_ID);
  if(String(WIFI_SSID).length() && String(WIFI_SSID)!="SEU_WIFI") {
    WiFi.setAutoReconnect(true); WiFi.begin(WIFI_SSID,WIFI_PASSWORD);
    configTime(0,0,"pool.ntp.org","time.google.com");
  }
  mqtt.begin(brokerHost.c_str(),brokerPort,network); mqtt.setOptions(30,true,1000);
  web.on("/",HTTP_GET,portal); web.on("/configure",HTTP_POST,configure); web.on("/time",HTTP_POST,syncTime); web.begin();
  Serial.printf("Rede: %s | Portal: http://%s | Usuario: admin | Senha: configurada em CONIC_AP_PASSWORD\n",apName.c_str(),WiFi.softAPIP().toString().c_str());
  Serial.println("Sem internet: conecte o notebook à rede e sincronize o horario pelo portal.");
}
void collect() {
  if(!sensorReady) sensorReady=connectSensor();
  if(!sensorReady) {Serial.println("BMP280 nao detectado em 0x76/0x77. Confira I2C e alimentacao.");return;}
  if(!clockReady()) {Serial.println("Relogio sem sincronizacao. Use o portal / NTP.");return;}
  float temperature=bmp.readTemperature(),pressure=bmp.readPressure()/100.0f;
  if(!isfinite(temperature)||!isfinite(pressure)||pressure<=0) {sensorReady=false;Serial.println("Leitura BMP280 invalida.");return;}
  if(queued==QUEUE_SIZE) {head=(head+1)%QUEUE_SIZE;--queued;++dropped;}
  pending[(head+queued)%QUEUE_SIZE]={time(nullptr),sequence++,temperature,pressure};++queued;
}
void sendPending() {
  if(!queued||!mqtt.connected()) return;
  Reading &r=pending[head]; tm utc; gmtime_r(&r.collected,&utc);
  char timestamp[32],payload[512]; strftime(timestamp,sizeof(timestamp),"%Y-%m-%dT%H:%M:%SZ",&utc);
  int length=snprintf(payload,sizeof(payload),"{\"device_id\":\"%s\",\"location_id\":\"%s\",\"collected_at\":\"%s\",\"sequence\":%lu,\"temperature_c\":%.3f,\"pressure_hpa\":%.3f,\"source\":\"sensor\"}",deviceId.c_str(),location.c_str(),timestamp,(unsigned long)r.sequence,r.temperature,r.pressure);
  if(length<=0||length>=sizeof(payload))return;
  if(mqtt.publish("conic/production/measurements",payload,false,1)){head=(head+1)%QUEUE_SIZE;--queued;Serial.println(payload);}
}
void loop() {
  web.handleClient(); mqtt.loop(); unsigned long now=millis();
  if(now-lastSample>=SAMPLE_INTERVAL_MS){lastSample=now;collect();}
  bool hasNetwork=WiFi.status()==WL_CONNECTED || WiFi.softAPgetStationNum()>0;
  if(hasNetwork&&!mqtt.connected()&&now-lastReconnect>=5000){lastReconnect=now;
    if(!mqtt.connect(deviceId.c_str(),brokerUser.c_str(),brokerPassword.c_str())) Serial.printf("MQTT indisponivel em %s:%u. Confira broker, credenciais e firewall.\n",brokerHost.c_str(),brokerPort);
  }
  sendPending();
  if(now-lastDiagnostic>=15000){lastDiagnostic=now;Serial.printf("Estado: sensor=%s relogio=%s clientesAP=%u MQTT=%s fila=%u descartes=%lu\n",sensorReady?"OK":"FALHA",clockReady()?"OK":"PENDENTE",WiFi.softAPgetStationNum(),mqtt.connected()?"OK":"OFF",(unsigned)queued,(unsigned long)dropped);}
  delay(5);
}
