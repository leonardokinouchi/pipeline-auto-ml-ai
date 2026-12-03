# CONIC — monitoramento ambiental

Aplicação local para ESP32 + BMP280: coleta MQTT, bancos isolados, detecção de
anomalias, comparação de modelos e painel Streamlit. Sem dependência do Colab.

## Começar neste computador

O ambiente Python já está instalado. Com o Mosquitto em execução:

```powershell
.\iniciar-demo.cmd
```

Abra **http://127.0.0.1:8501**. O comando prepara cinco dias de histórico
sintético, treina o ambiente `bmp280-demo`, inicia os coletores de teste e
produção e publica novas medições mock a cada dois segundos. Eventos simulados
duram 90 segundos, começando seis minutos após o início do simulador e repetindo
a cada quinze minutos, com tempo de recuperação entre eles. Pressione
**Ctrl+C no terminal de execução** para encerrar
o painel, os coletores e o simulador. O Mosquitto instalado continua funcionando.
Execute apenas uma instância de `run` por broker; os IDs dos coletores são fixos
para manter suas sessões MQTT entre reinicializações.

Para usar somente sensores reais, encerre a demonstração e execute:

```powershell
.\iniciar-producao.cmd
```

O painel permite alternar a base; esse comando não inicia o gerador mock.
Dados de teste anteriores são preservados e continuam acessíveis.

## Instalar em outra máquina

Python 3.12+ e Mosquitto são necessários. A versão validada neste computador é
Python 3.14.3, Windows, com as dependências em `requirements-lock.txt`.

```powershell
.\instalar.ps1
```

Alternativa sem script PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m conic.cli init
```

## Utilizar o painel

- **Monitoramento:** leituras, curvas, pontuações, limiar e estado do coletor.
- **Modelo em uso:** consultar o método, a versão e os dados de treinamento, ou trocar o modelo.
- **Experimentos:** treinar por ambiente ou geral, comparar métodos e baixar relatórios.
- **Dados e eventos:** exportar CSV e classificar períodos habituais, eventos ou desconhecidos.
- **Metodologia:** protocolo de avaliação e limitações do experimento.

As medições aparecem ao vivo. A análise trabalha com **minutos completos**,
usando o histórico das cinco janelas anteriores com dados. Um novo dispositivo requer
aproximadamente seis minutos de histórico contínuo para a primeira análise.
Sem modelo ou histórico suficiente, o painel indica que está aguardando análise.
Após uma interrupção superior a cinco minutos, a janela de histórico reinicia.
Painel, gráficos, datas dos experimentos, registro de eventos, exportações CSV/JSON
e comandos usam o horário de Brasília (`America/Sao_Paulo`), com offset explícito
nas exportações. O banco, o protocolo MQTT e os artefatos científicos originais
permanecem em UTC; a conversão é feita na apresentação, preservando os instantes.

## Bancos e arquivos

| Ambiente | Banco | Tópico MQTT |
|---|---|---|
| Teste | `data/test/measurements.sqlite3` | `conic/test/measurements` |
| Produção | `data/production/measurements.sqlite3` | `conic/production/measurements` |

O gerador escreve exclusivamente em teste. O coletor de teste aceita apenas
`source=mock`; o de produção aceita apenas `source=sensor`. A API de armazenamento
e triggers de produção rejeitam dados mock. A identidade do ambiente é registrada
no próprio banco. Teste e produção também mantêm **modelos separados**.

`location_id` identifica a sala/laboratório; `test` e `production` identificam o
ambiente de execução. A origem declarada na mensagem evita mistura acidental;
a autenticação efetiva do dispositivo depende de usuários e ACLs do broker.

SQLite utiliza WAL, transações, timeout para concorrência e deduplicação por
dispositivo + instante de coleta + sequência. A inicialização atualiza os bancos
da primeira versão sem apagar medições. Dados, modelos e logs não são versionados.

Cada experimento mantém em `data/<ambiente>/models/`:

- `.joblib`: modelos, pré-processamento e limiares.
- `.json`: configuração, métricas, versões e hash dos dados.
- `.csv`: cópia dos dados utilizados, incluindo os rótulos naquele momento.

Rótulos corrigidos depois não modificam relatórios antigos. Treine uma nova
versão para usar novas classificações. Somente arquivos de modelo criados pela
aplicação devem ser carregados. Logs dos serviços ficam em `data/logs/`.

Para armazenamento contínuo fora da pasta sincronizada do projeto, configure
`CONIC_DATA_DIR`, por exemplo `$env:CONIC_DATA_DIR = "$env:LOCALAPPDATA/CONIC/data"`.
Todos os comandos devem usar a mesma variável. Isso aponta para uma nova base;
não move arquivos existentes automaticamente.

## Treinamento e avaliação

Os dados são agregados por dispositivo e ambiente em minutos completos.
Características: temperatura, pressão, suas variações por minuto e desvios das
médias das cinco janelas anteriores com dados. Rótulos nunca são características de entrada.

O experimento divide **instantes distintos** em 60% treino, 20% calibração e
20% teste, preservando a ordem temporal. Escalas e modelos são ajustados apenas
no treino. Eventos conhecidos são excluídos do treino e da referência de calibração.
Referência sem rótulo é assumida habitual, e essa suposição aparece no relatório.

Métodos: referência estatística com escala robusta, Isolation Forest e Local
Outlier Factor com detecção de novidades. O limiar usa o quantil de pontuação da
calibração habitual, com taxa alvo configurável. Essa taxa não garante o número
de falsos alarmes em novos dados.

Se houver eventos e condições habituais rotulados na calibração, a seleção usa
o maior F1 desse período. Caso contrário, Isolation Forest é o padrão, sem alegar
que seja o melhor. O período de teste **nunca escolhe o modelo automaticamente**.

### Comparar e ativar manualmente

Na aba Experimentos, selecione a versão do experimento. A tabela e o gráfico
comparam os três métodos. F1, precisão e sensibilidade maiores são desejáveis;
falsos alertas e custo computacional menores também. O atraso considera somente
eventos detectados, por isso não deve ser interpretado isoladamente.

No topo do painel, abra **Trocar modelo**, escolha o experimento de origem e o
método em **Modelo para ativar**. Clique em **Ativar modelo escolhido**.
Isso utiliza o modelo já treinado, cria uma nova versão de ativação e preserva
os artefatos e métricas do treinamento original. O coletor usa o método escolhido
nas próximas medições; previsões anteriores permanecem ligadas à versão anterior.
A ativação registra o experimento de origem, a escolha manual e o início do uso.
Selecionar novamente o método já em uso do mesmo treinamento não cria outra versão.

O painel distingue treinamento de ativação manual e mostra o método em uso.
Para a comparação científica, prefira critérios definidos na calibração;
uma escolha manual feita após consultar o teste precisa ser avaliada em novos dados.

Relatórios incluem precisão, sensibilidade, F1, leituras com falso alerta por
hora normal observada, eventos detectados, atraso médio nos eventos detectados,
tempo de treino e custo de inferência. Métricas de qualidade ficam indisponíveis
sem as duas classes rotuladas. Eventos são sequências de minutos rotulados;
intervalos sem observações não entram no denominador de horas normais.

É possível treinar um modelo geral (`__all__`) e modelos por ambiente. No
monitoramento, um modelo local tem prioridade; o geral funciona como alternativa.
O painel permite consultar e exportar os relatórios de ambos. Para comparação
científica, mantenha o mesmo conjunto de dados e protocolo entre os escopos.

Os mínimos técnicos são 150 janelas válidas e 100 instantes distintos. Esses
mínimos não substituem uma coleta representativa de dias e condições diferentes.
O modelo fica fixo até novo treinamento. Inferência registra apenas janelas com
novas medições posteriores ao período utilizado no experimento.

## Comandos individuais

```powershell
# Histórico mock com eventos, somente teste
.\.venv\Scripts\python.exe -m conic.cli mock --count 7200 --events --location sala-a

# Coletores contínuos: executar em terminais separados
.\.venv\Scripts\python.exe -m conic.cli collect --env test
.\.venv\Scripts\python.exe -m conic.cli collect --env production

# Publicador mock: normal, anomaly ou mixed
.\.venv\Scripts\python.exe -m conic.cli simulate --location sala-a --scenario mixed

# Experimento local e geral
.\.venv\Scripts\python.exe -m conic.cli train --env test --location sala-a
.\.venv\Scripts\python.exe -m conic.cli train --env test --location __all__

# Exportação e estado
.\.venv\Scripts\python.exe -m conic.cli export --env test --output data/export.csv
.\.venv\Scripts\python.exe -m conic.cli status --env production

# Painel sem iniciar serviços de coleta
.\.venv\Scripts\python.exe -m streamlit run app.py

# Verificação
.\.venv\Scripts\python.exe -m pytest -q
```

## Conectar ESP32 + BMP280

O firmware está em `firmware/esp32_bmp280/esp32_bmp280.ino`, preparado e compilado
para **ESP32 clássico / Dev Module**. Outras variantes exigem ajustar a placa e
os pinos. Conexões padrão:

| BMP280 | ESP32 |
|---|---|
| VCC | 3V3 |
| GND | GND |
| SDA / SDI | GPIO 21 |
| SCL / SCK | GPIO 22 |

Confira a identificação dos pinos do seu módulo. Se o módulo expõe CS e SDO,
configure-os para I²C conforme sua documentação. O firmware procura endereços
0x76 e 0x77. A temperatura pode sofrer influência da placa e do próprio sensor;
posicionamento e condições de montagem devem constar na metodologia.

1. Copie `config.example.h` para **`conic_secrets.h` na mesma pasta**.
2. Configure Wi-Fi, IPv4 do computador, credenciais MQTT e `LOCATION_ID`.
3. Use identificadores simples, sem aspas ou barras invertidas.
4. Compile e grave com PlatformIO, indicando a porta serial da placa:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-firmware.txt
.\.venv\Scripts\python.exe -m platformio run --project-dir firmware
.\.venv\Scripts\python.exe -m platformio run --project-dir firmware --target upload --upload-port COM3
.\.venv\Scripts\python.exe -m platformio device monitor --baud 115200 --port COM3
```

O firmware sincroniza o relógio por NTP, coleta a cada dez segundos e publica com
QoS 1 sem retenção. Mantém até 120 leituras em RAM durante falhas de conexão
(aproximadamente vinte minutos). Ao lotar, descarta a mais antiga e informa no
Serial; reiniciar ou desligar a placa perde esse buffer. Pressão é enviada em hPa.

## Mosquitto e rede local

O serviço instalado neste computador foi encontrado ativo em **127.0.0.1:1883**,
acessível localmente. O ESP32 precisará de um listener na interface da LAN e de
uma regra de firewall apropriada. Os arquivos em `config/` são exemplos de
listener, autenticação e ACL; não substituem automaticamente sua configuração.

Use `mosquitto_passwd` para criar usuários distintos de coletor, sensor e mock
e limite seus tópicos conforme o exemplo de ACL. MQTT sem TLS deve ficar na rede
local de confiança. O firmware fornecido usa TCP local, sem TLS.

O Python lê:

- `CONIC_MQTT_HOST` e `CONIC_MQTT_PORT` (padrões 127.0.0.1 e 1883).
- `CONIC_MQTT_USERNAME` e `CONIC_MQTT_PASSWORD`.
- `CONIC_MQTT_TLS=1` e `CONIC_MQTT_CA` para broker TLS (lado Python).

Com ACLs distintas, rode o simulador e os coletores em terminais separados com
as credenciais correspondentes. O comando `run --demo` compartilha as variáveis
de credenciais entre seus serviços e é destinado ao broker local de demonstração.

O coletor usa sessão persistente, reconexão automática e confirma QoS 1 depois
de gravar no banco. Mensagens inválidas são rejeitadas, contadas e confirmadas
para não bloquear a fila. A sobrevivência das filas a reinicializações do broker
depende da configuração de persistência dele.

## Contrato MQTT

```json
{
  "device_id": "esp32-001",
  "location_id": "laboratorio",
  "collected_at": "2026-10-05T12:00:00Z",
  "sequence": 123,
  "temperature_c": 24.6,
  "pressure_hpa": 1013.2,
  "source": "sensor"
}
```

`event_label` é opcional: 0 habitual, 1 evento e null desconhecido.
Mensagens precisam ter valores numéricos finitos, pressão positiva, sequência
inteira não negativa e horário com fuso; dados com mais de cinco minutos no
futuro são rejeitados. Mensagens retidas também são rejeitadas.

## Limites de validação

A aplicação e o firmware compilado foram verificados por software. A leitura
física do BMP280 e a transmissão do ESP32 ainda precisam de validação na placa.
Resultados mock demonstram a pipeline, não o desempenho em ambientes reais.
Alertas identificam desvios do padrão; não atribuem causas físicas.

Documentação das bibliotecas: [Paho MQTT](https://eclipse.dev/paho/clients/python/docs/),
[Arduino MQTT](https://github.com/256dpi/arduino-mqtt),
[Adafruit BMP280](https://adafruit.github.io/Adafruit_BMP280_Library/html/class_adafruit___b_m_p280.html),
[Streamlit](https://docs.streamlit.io/), [scikit-learn](https://scikit-learn.org/stable/).
# Conexão direta com o ESP32

O firmware oferece uma rede própria `CONIC-ESP32-…`, portal em `http://192.168.4.1`, configuração persistente do broker e sincronização de horário pelo navegador sem internet. Consulte [o guia de conexão direta](firmware/CONEXAO-DIRETA.md) para gravar, conectar e preparar o Mosquitto. É necessário regravar a placa para usar essa funcionalidade.

