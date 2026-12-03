# ESP32 com rede própria (sem roteador)

1. Abra `esp32_bmp280/esp32_bmp280.ino` na Arduino IDE e grave a versão atualizada. WebServer e Preferences fazem parte do pacote ESP32; mantenha as bibliotecas MQTT de Joel Gaehwiler e Adafruit BMP280.
2. O firmware cria `CONIC-ESP32-XXXXXX`. A senha inicial é `conic2802026`; personalize `CONIC_AP_PASSWORD` em `conic_secrets.h` antes da gravação. Essa senha também protege o portal, com usuário `admin`.
3. Conecte o notebook nessa rede. Mantenha a conexão mesmo que o Windows indique ausência de internet.
4. Abra http://192.168.4.1 no notebook que executa o Mosquitto. Entre no portal, clique em **Usar IP desta conexão**, preencha porta, ambiente e usuário/senha do MQTT e salve. Esse botão só é adequado se o broker está no próprio notebook conectado diretamente à placa.
5. Clique em **Sincronizar com o horário do notebook**. O relógio do notebook precisa estar correto. Repita após cada reinício do ESP32 quando estiver sem NTP.
6. Execute `iniciar-producao.cmd`, abra http://127.0.0.1:8501 e selecione Produção. O computador precisa permanecer ligado, com Mosquitto e coletor ativos.

## Broker e firewall

O portal configura o ESP32; não muda o Mosquitto nem o firewall do computador. Se MQTT continuar desconectado, confirme um listener na interface acessível ao ESP32 (IP do notebook mostrado no portal) e autenticação compatível. Um broker restrito a 127.0.0.1 não aceita a placa.

Exemplo de diretivas para adaptar na configuração do Mosquitto, preservando seu listener local e sua configuração existente:

```conf
# Substitua pelo IP atual do notebook na rede do ESP32.
listener 1883 192.168.4.2
allow_anonymous false
# Caminho absoluto de arquivo criado com mosquitto_passwd.
password_file C:/caminho/conic-passwords
```

Não duplique um listener já vinculado a todas as interfaces. Configure o coletor com `CONIC_MQTT_USERNAME` e `CONIC_MQTT_PASSWORD` correspondentes. Restrinja a regra de entrada do firewall à interface/rede direta do ESP32 e porta TCP do broker. Confira o perfil de rede atribuído pelo Windows: uma regra apenas de perfil privado não funciona se essa conexão estiver classificada como pública. Não desative o firewall. Após ajustar o broker, reinicie seu serviço e valide o diagnóstico MQTT do portal.

## Modos e persistência

A rede própria permanece ativa. Se WIFI_SSID/WIFI_PASSWORD válidos estiverem compilados, a placa também tenta conectar ao roteador e sincronizar por NTP. Em modo direto, o notebook fornece o horário pelo navegador. O ESP32 envia datas UTC; o painel converte para Brasília.

Host, porta, ambiente e credenciais MQTT são persistidos na memória NVS. Configurações salvas têm prioridade sobre os valores iniciais do firmware, inclusive após regravação que preserve NVS. A senha MQTT não é exibida: campo vazio mantém a existente; há opção explícita para limpar.

As leituras aguardam envio em uma fila RAM de 120 posições (~20 minutos com intervalo de 10 s). Ao lotar, descarta a mais antiga e incrementa o contador. Desligar a placa perde essa fila. Não permite trocar o ambiente enquanto há leituras pendentes, para evitar reclassificá-las. Não permite grandes ajustes do relógio com fila pendente. O recebimento MQTT QoS 1 confirma chegada ao broker, não gravação final no banco.

O portal usa HTTP e autenticação básica dentro da rede protegida por senha; use somente na rede local confiável. O firmware MQTT atual não usa TLS. Não exponha portal ou broker à internet.

## Diagnóstico

Monitor Serial em 115200 baud e portal exibem sensor, relógio, MQTT e fila separadamente. Sensor ausente: confira 3,3 V, GND, SDA 21/SCL 22 (ESP32 clássico), endereço 0x76/0x77 e modelo do módulo. Relógio pendente: sincronize pelo portal. MQTT indisponível: confira IP, listener, credenciais e firewall. Relógio sincronizado não resolve sensor ausente.

Validação física necessária: ligar sem roteador, sincronizar, receber dados reais na produção, interromper/reconectar Wi-Fi e reiniciar a placa. A compilação não substitui esses testes.
