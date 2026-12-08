# Multicast com inscrição dinâmica e níveis de qualidade em P4

Trabalho final de Redes de Computadores.

Neste trabalho implementamos, em P4, um switch com multicast que descobre sozinho quais hosts querem receber cada grupo e qual qualidade cada um quer. A inscrição usa o IGMPv2 que o próprio Linux envia, e o switch guarda os membros em registradores, sem controlador durante a execução. O conteúdo é dividido em três camadas (base, média e alta), e cada receptor escolhe até qual camada recebe. A solução roda no BMv2/Mininet da disciplina e foi validada com 24 verificações automáticas, que olham o que chegou em cada host, inclusive nos que não deveriam receber nada.

## Como executar

Copie a pasta para dentro de `tutorials/exercises/` (o `Makefile` usa `../../utils/`).

```bash
cd ~/tutorials/exercises/mcast_t4
make run
```

No CLI do Mininet:

```
mininet> pingall
mininet> source testes.txt
```

Para encerrar: `exit`, depois `make stop` e `make clean`.

| Arquivo | Função |
|---|---|
| `basic.p4` | programa do switch |
| `pod-topo/topology.json` | 4 hosts e 1 switch |
| `pod-topo/s1-runtime.json` | rotas, grupos cadastrados e grupo de replicação |
| `mcast_test.py` | testes automáticos (roda em H1) |
| `mcast_receiver.py` | receptor manual e agente dos testes |
| `mcast_sender.py` | emissor manual |
| `mcast_common.py` | constantes e funções comuns |
| `testes.txt` | inicia os agentes e roda os testes |


## Demonstração manual

1. `make run` e `pingall`: o unicast funciona.
2. Iniciar dois receptores, um completo e um só com a camada base. H4 fica de fora.
   ```
   mininet> h2 python3 mcast_receiver.py 239.1.1.1 > /tmp/h2.log &
   mininet> h3 python3 mcast_receiver.py 239.1.1.1 --nivel 0 > /tmp/h3.log &
   mininet> h1 python3 mcast_sender.py 239.1.1.1 --pacotes 12
   mininet> h2 cat /tmp/h2.log
   mininet> h3 cat /tmp/h3.log
   ```
   H2 recebe os 12 pacotes; H3, apenas os 4 da camada 0.
3. Mostrar o estado no switch, em outro terminal:
   ```
   simple_switch_CLI --thrift-port 9090
   RuntimeCmd: register_read MyIngress.membros 0
   RuntimeCmd: register_read MyIngress.bloqueio_c1 0
   RuntimeCmd: register_read MyEgress.copias_entregues
   RuntimeCmd: register_read MyEgress.copias_podadas
   ```
   `membros = 6` (binário `0110`) indica as portas 2 e 3; `bloqueio_c1 = 4` indica que a porta 3 não quer a camada 1.
4. `h1 pkill -f mcast_receiver.py`, ler `membros` de novo (volta a 0).
5. `source testes.txt` e comentar o resultado.

