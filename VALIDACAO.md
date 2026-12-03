# Validação da versão 1.0.0

Validação em 5 de outubro de 2026, Windows, Python 3.14.3.

## Verificações de software

- Suíte com 29 testes: armazenamento, migração inicial, deduplicação, proteção
  de produção, validação do contrato MQTT, extração temporal de características,
  treinamento, versionamento, modelo geral e precedência local.
- Teste com Mosquitto real: entrega QoS 1, mensagens inválidas, isolamento e
  reconexão automática após reiniciar uma instância temporária do broker.
- Teste do painel pelo Streamlit AppTest: treinamento, gráficos com inferências
  e estado vazio da base de produção.
- Teste do launcher: execução com encerramento automático e ausência de
  processos filhos remanescentes.
- Cadência: características equivalentes para leituras por minuto e leituras
  repetidas a cada dois segundos, após agregação.
- Seleção: alterar rótulos do teste independente não altera a seleção feita
  pelos eventos de calibração.
- Dependências: `pip check` sem inconsistências.

## Firmware

Compilação PlatformIO para `esp32dev`, plataforma Espressif32 6.12.0,
Adafruit BMP280 2.6.8 e MQTT 2.5.2: sucesso.
Uso reportado: 48.712 bytes de RAM (14,9%) e 799.661 bytes de flash (61,0%).
A compilação utiliza configuração de exemplo sem credenciais reais.

## Demonstração local

Coletores conectados ao serviço Mosquitto instalado, simulador publicando no
tópico de teste, medições armazenadas e inferências registradas por versão.
Painel inspecionado no navegador em `http://127.0.0.1:8501`.
Base de produção preservada sem medições mock.

## Pendente no hardware

A placa e o BMP280 precisam ser conectados, configurados e testados fisicamente.
O broker atual escuta somente no loopback; o acesso da placa exige configurar
listener LAN, autenticação/ACL e firewall. A montagem e o ambiente de coleta
determinam a validade das medidas e dos resultados científicos.

Resultados sintéticos validam a integração. Não comprovam a precisão de
detecção em ambientes reais nem constituem validação de operação contínua
de longa duração.
