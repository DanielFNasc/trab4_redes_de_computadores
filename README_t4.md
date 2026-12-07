# Multicast com inscrição dinâmica e níveis de qualidade em P4

Trabalho final de Redes de Computadores. Base: o encaminhamento do Trabalho 1.

## 1. Problema

Quando um host precisa enviar o mesmo conteúdo a vários outros (vídeo ao vivo, por exemplo), há duas saídas ruins: enviar uma cópia unicast para cada um, o que multiplica o tráfego no emissor, ou inundar todas as portas, o que entrega dados a quem não pediu.

O multicast resolve isso: o emissor envia um pacote e o switch o replica. Falta o switch saber **quem quer receber** e, como os receptores têm capacidades diferentes, **quanto cada um quer receber**.

## 2. Solução

O próprio plano de dados aprende as inscrições, sem controlador durante a execução:

- cada host entra e sai de grupos com **IGMPv2** (Join e Leave), enviado pelo próprio kernel do Linux;
- o switch guarda em registradores quais portas são membros de cada grupo;
- o conteúdo é dividido em três **camadas** (0 = base, 1 = média, 2 = alta), e cada receptor pode pedir até qual camada quer receber.

| Tráfego que chega | O que o switch faz |
|---|---|
| Unicast IPv4 | encaminha pela `ipv4_lpm` e decrementa o TTL |
| IGMPv2 Join ou Leave | atualiza os membros; não repassa |
| UDP para um grupo, porta 5001 | registra o nível pedido; não repassa |
| UDP para um grupo, porta 5000 | replica para os membros que querem aquela camada |
| UDP para um grupo, outra porta | replica para todos os membros |
| Outro multicast, grupo não cadastrado ou TTL ≤ 1 | descarta |

Em relação ao Trabalho 1, o filtro que só deixava passar ICMP foi removido: ele era um requisito daquele trabalho, e o multicast depende de IGMP e UDP.

## 3. Topologia

```
   h1 10.0.1.1 ──p1┐        ┌p2── h2 10.0.2.2
                   │   s1   │
   h3 10.0.3.3 ──p3┘        └p4── h4 10.0.4.4
```

Grupos cadastrados: `239.1.1.1` e `239.1.1.2`.

Em cada host, além da rota padrão e do ARP estático, o `topology.json` adiciona a rota para `224.0.0.0/4` e força o IGMPv2 (o padrão do Linux é o IGMPv3, que o switch não interpreta).

## 4. Funcionamento

### 4.1 Parser

`ethernet → ipv4 → [opção de 4 bytes] → igmp | udp → [1 byte de aplicação]`

O Linux envia IGMP com a opção IP *Router Alert*, então o cabeçalho IPv4 tem 24 bytes (`ihl = 6`). O parser trata os dois tamanhos, e o checksum é calculado com a fórmula correspondente a cada um.

### 4.2 Estado no plano de dados

Cada registrador tem uma posição por grupo, com uma máscara de 8 bits (bit 0 = porta 1).

| Registrador | Significado |
|---|---|
| `membros` | portas que enviaram Join |
| `bloqueio_c1` | portas que não querem a camada 1 |
| `bloqueio_c2` | portas que não querem a camada 2 |

Para um pacote de dados da camada *c*:

```
destinos = membros AND NOT bloqueio_c AND NOT porta_de_entrada
```

Se `destinos` for zero, o pacote é descartado já no ingress.

### 4.3 Replicação e poda

O BMv2 replica um pacote para um **grupo de replicação**, definido no `s1-runtime.json` com as portas 1 a 4. Esse grupo é fixo. A seleção acontece no egress, executado uma vez por cópia: se o bit da porta de saída não está em `destinos`, a cópia é descartada.

Nas cópias entregues, o TTL é decrementado e o MAC de origem passa a ser o do switch naquela porta (`08:00:00:00:0P:00`). O MAC e o IP de destino continuam sendo os do grupo.

## 5. Decisões de implementação

- **Grupo de replicação fixo com poda no egress.** Alterar os grupos do BMv2 exige o plano de controle. Com a poda, um Join passa a valer no pacote seguinte, só com registradores.
- **Tabela de grupos cadastrados.** `grupos_multicast` define quais endereços são aceitos e a posição de cada um nos registradores. Evita colisões de hash e impede que um host crie grupos arbitrários.
- **Nível separado da inscrição.** O Linux repete o Join alguns segundos depois do primeiro. Se o Join definisse o nível, a repetição apagaria a escolha do receptor. Por isso o nível fica em registradores de bloqueio, que o Join não toca. O Leave os limpa.
- **Padrão sem bloqueio.** Um receptor IGMP comum, que não conhece as camadas, recebe tudo.
- **IGMP consumido.** As mensagens não são repassadas. Assim cada host se considera o único membro na sua porta e sempre envia o Leave ao sair.
- **Pedido de nível em UDP.** O IGMPv2 não tem campo para isso. Usamos um datagrama para o próprio grupo, porta 5001, com 1 byte.
- **Tabela aplicada uma vez.** O compilador do BMv2 não aceita a mesma tabela em pontos com sucessores diferentes, então o grupo é escolhido antes (campo do IGMP ou IP de destino) e consultado uma só vez.

## 6. Como executar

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

## 7. Testes

### 7.1 Método

`testes.txt` inicia um agente em cada host. `mcast_test.py`, em H1, comanda os agentes por arquivos em `mcast_obs/` (fora da rede testada), transmite e compara o que **cada host** recebeu, inclusive os que não deveriam receber nada.

Cada agente observa dois pontos: a **interface** (`AF_PACKET`), que mostra o que o switch entregou, e a **aplicação** (socket UDP). A captura na interface é essencial: o kernel descarta multicast de grupos em que o host não entrou, então um switch que inundasse todas as portas passaria despercebido em um teste só com sockets.

### 7.2 Cobertura (24 verificações)

| Área | Verificações |
|---|---|
| Unicast | ping com TTL decrementado; UDP de ida e volta |
| Inscrição | grupo sem membros; só inscritos recebem; TTL e MAC das cópias; IGMP não repassado; emissor sem cópia própria; dois grupos isolados (A e B); grupo não cadastrado; todos saem |
| Descartes | ICMP para grupo; TTL 1; controle positivo |
| Em transmissão | entrada no meio; saída no meio; não membro sem nada |
| Níveis | três níveis simultâneos; Join repetido; troca em tempo real; nível inválido; sair e entrar de novo; nível independente por grupo (A e B) |

O resultado aparece no terminal e é salvo em `mcast_obs/relatorio.txt`.

## 8. Roteiro de demonstração

1. Explicar o problema (seção 1) e a tabela da seção 2.
2. `make run` e `pingall`: o unicast funciona.
3. Iniciar dois receptores, um completo e um só com a camada base. H4 fica de fora.
   ```
   mininet> h2 python3 mcast_receiver.py 239.1.1.1 > /tmp/h2.log &
   mininet> h3 python3 mcast_receiver.py 239.1.1.1 --nivel 0 > /tmp/h3.log &
   mininet> h1 python3 mcast_sender.py 239.1.1.1 --pacotes 12
   mininet> h2 cat /tmp/h2.log
   mininet> h3 cat /tmp/h3.log
   ```
   H2 recebe os 12 pacotes; H3, apenas os 4 da camada 0.
4. Mostrar o estado no switch, em outro terminal:
   ```
   simple_switch_CLI --thrift-port 9090
   RuntimeCmd: register_read MyIngress.membros 0
   RuntimeCmd: register_read MyIngress.bloqueio_c1 0
   RuntimeCmd: register_read MyEgress.copias_entregues
   RuntimeCmd: register_read MyEgress.copias_podadas
   ```
   `membros = 6` (binário `0110`) indica as portas 2 e 3; `bloqueio_c1 = 4` indica que a porta 3 não quer a camada 1.
5. `h1 pkill -f mcast_receiver.py`, ler `membros` de novo (volta a 0).
6. `source testes.txt` e comentar o resultado.

## 9. Evidências

Anexar, a partir da execução na VM:

- saída de `make run` (compilação sem erros);
- `mcast_obs/relatorio.txt`;
- saída dos comandos `register_read` do roteiro;
- capturas em `pcaps/`: comparar `s1-eth1_in.pcap` (um pacote enviado) com os `_out.pcap` das portas 2, 3 e 4.

## 10. Limitações

- Um único switch; não há roteamento multicast entre switches.
- Até 8 portas e 16 grupos; os grupos aceitos são cadastrados no runtime.
- Somente IGMPv2, sem *querier* e sem expiração: se um Leave se perder, a porta continua membro.
- Join e pedido de nível não são autenticados, e o checksum do IGMP não é verificado.
- Datagramas multicast devem caber em um quadro (fragmentos seguintes são descartados).
- Pacotes IPv4 com mais de 4 bytes de opções são descartados.
