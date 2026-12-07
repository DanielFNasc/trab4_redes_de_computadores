#!/usr/bin/env python3
"""
Receptor multicast.

Modo manual (demonstração):

  h2 python3 mcast_receiver.py 239.1.1.1 > /tmp/h2.log &
  h3 python3 mcast_receiver.py 239.1.1.1 --nivel 1 > /tmp/h3.log &

Modo agente (usado por mcast_test.py, ver testes.txt):

  h2 python3 mcast_receiver.py --agente h2 > /tmp/mcast_h2.log 2>&1 &

O agente obedece a comandos gravados em mcast_obs/ (canal fora da rede
testada) e registra duas coisas:

  rede : o que o switch realmente entregou na interface (socket AF_PACKET);
  app  : o que chegou à aplicação (socket UDP comum).

A captura na interface é necessária porque o kernel descarta multicast de
grupos em que o host não entrou: olhando só a aplicação, um switch que
enviasse tudo para todos pareceria correto.

Precisa de root (no Mininet os hosts já são root). Apenas biblioteca padrão.
"""

import argparse
import os
import select
import signal
import socket
import struct
import sys
import time

import mcast_common as mc

ETH_P_IP = 0x0800
PACKET_OUTGOING = 4
PACKET_LOOPBACK = 5


def socket_dados():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", mc.PORTA_DADOS))
    return s


# ----------------------------------------------------------------------
# Modo manual
# ----------------------------------------------------------------------

def manual(grupo, nivel):
    ip = mc.ip_local()
    sock = socket_dados()
    mc.preparar_envio(sock, ip)
    mc.entrar(sock, grupo, ip)
    print("entrei no grupo %s" % grupo, flush=True)
    if nivel is not None:
        time.sleep(0.2)
        mc.enviar_nivel(sock, grupo, nivel)
        print("pedi o nível %d" % nivel, flush=True)
    try:
        while True:
            payload, origem = sock.recvfrom(65535)
            obj = mc.ler_dados(payload)
            if obj and obj.get("grupo") == grupo:
                print("recebido  seq=%-3d camada=%d de %s"
                      % (obj["seq"], obj["camada"], origem[0]), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        mc.sair(sock, grupo, ip)
        print("saí do grupo %s" % grupo, flush=True)


# ----------------------------------------------------------------------
# Modo agente
# ----------------------------------------------------------------------

class Agente:

    def __init__(self, host):
        self.host = host
        self.ip = mc.HOST_IP[host]
        self.grupos = set()
        self.limpar()

        self.app = socket_dados()
        mc.preparar_envio(self.app, self.ip)

        self.eco = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.eco.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.eco.bind((self.ip, mc.PORTA_ECO))

        # Com ETH_P_IP o socket só vê pacotes que chegam, não os que saem.
        self.rede = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                                  socket.htons(ETH_P_IP))
        self.rede.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 21)
        self.rede.bind(("eth0", ETH_P_IP))

        for s in (self.app, self.eco, self.rede):
            s.setblocking(False)

    def limpar(self):
        self.vistos_rede = []
        self.vistos_app = []
        self.vistos_igmp = []

    # --- captura ---------------------------------------------------------

    def ler_rede(self):
        quadro, end = self.rede.recvfrom(65535)
        if end[2] in (PACKET_OUTGOING, PACKET_LOOPBACK) or len(quadro) < 34:
            return
        ip = quadro[14:]
        ihl = (ip[0] & 0x0F) * 4
        proto = ip[9]
        destino = socket.inet_ntoa(ip[16:20])
        if not 224 <= ip[16] <= 239:
            return
        if proto == socket.IPPROTO_IGMP:
            self.vistos_igmp.append({"grupo": destino})
            return
        item = {
            "grupo": destino,
            "proto": proto,
            "ttl": ip[8],
            "mac_origem": ":".join("%02x" % b for b in quadro[6:12]),
        }
        if proto == socket.IPPROTO_UDP:
            porta = struct.unpack("!H", ip[ihl + 2:ihl + 4])[0]
            item["porta"] = porta
            if porta == mc.PORTA_DADOS:
                item.update(mc.ler_dados(ip[ihl + 8:]) or {})
        else:
            item["bruto"] = ip[ihl:].hex()
        item["grupo"] = destino
        self.vistos_rede.append(item)

    def ler_app(self):
        payload, _ = self.app.recvfrom(65535)
        obj = mc.ler_dados(payload)
        if obj:
            self.vistos_app.append(obj)

    def ler_eco(self):
        dados, origem = self.eco.recvfrom(65535)
        self.eco.sendto(dados, origem)

    def esvaziar(self, espera):
        leitores = {self.rede: self.ler_rede, self.app: self.ler_app,
                    self.eco: self.ler_eco}
        prontos, _, _ = select.select(list(leitores), [], [], espera)
        for s in prontos:
            while True:
                try:
                    leitores[s]()
                except BlockingIOError:
                    break
                except OSError as exc:
                    print("erro de leitura: %s" % exc, flush=True)
                    break

    # --- comandos --------------------------------------------------------

    def join_repetido(self, grupo):
        """Reenvia um IGMPv2 Join, como o Linux faz alguns segundos depois."""
        msg = struct.pack("!BBH4s", 0x16, 0, 0, socket.inet_aton(grupo))
        msg = struct.pack("!BBH4s", 0x16, 0, mc.checksum(msg),
                          socket.inet_aton(grupo))
        with socket.socket(socket.AF_INET, socket.SOCK_RAW,
                           socket.IPPROTO_IGMP) as s:
            mc.preparar_envio(s, self.ip, ttl=1)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_OPTIONS,
                         b"\x94\x04\x00\x00")  # Router Alert
            s.sendto(msg, (grupo, 0))

    def executar(self, cmd):
        acao = cmd["acao"]
        grupo = cmd.get("grupo")
        if acao == "entrar" and grupo not in self.grupos:
            mc.entrar(self.app, grupo, self.ip)
            self.grupos.add(grupo)
        elif acao == "sair" and grupo in self.grupos:
            mc.sair(self.app, grupo, self.ip)
            self.grupos.discard(grupo)
        elif acao == "nivel":
            mc.enviar_nivel(self.app, grupo, cmd["nivel"])
        elif acao == "join_repetido":
            self.join_repetido(grupo)
        elif acao == "reset":
            for g in list(self.grupos):
                mc.sair(self.app, g, self.ip)
            self.grupos.clear()
            time.sleep(0.1)
            self.esvaziar(0)
            self.limpar()

        resposta = {"id": cmd["id"], "host": self.host}
        if acao == "coletar":
            self.esvaziar(0)
            resposta["rede"] = self.vistos_rede
            resposta["app"] = self.vistos_app
            resposta["igmp"] = self.vistos_igmp
        return resposta

    def rodar(self):
        os.makedirs(mc.DIR_OBS, exist_ok=True)
        arq_cmd = os.path.join(mc.DIR_OBS, "cmd_%s.json" % self.host)
        arq_ack = os.path.join(mc.DIR_OBS, "ack_%s.json" % self.host)
        antigo = mc.ler_json(arq_cmd)
        ultimo = antigo["id"] if antigo else None
        print("agente %s (%s) pronto" % (self.host, self.ip), flush=True)

        while True:
            self.esvaziar(0.05)
            cmd = mc.ler_json(arq_cmd)
            if not cmd or cmd["id"] == ultimo:
                continue
            ultimo = cmd["id"]
            try:
                resposta = self.executar(cmd)
            except OSError as exc:
                resposta = {"id": cmd["id"], "erro": str(exc)}
            mc.salvar_json(arq_ack, resposta)


def main():
    ap = argparse.ArgumentParser(description="Receptor multicast.")
    ap.add_argument("grupo", nargs="?", help="grupo (modo manual)")
    ap.add_argument("--nivel", type=int, choices=(0, 1, 2),
                    help="maior camada desejada (padrão: todas)")
    ap.add_argument("--agente", metavar="HOST",
                    help="modo agente para os testes automáticos")
    args = ap.parse_args()

    # pkill (SIGTERM) encerra como Ctrl-C, saindo do grupo.
    signal.signal(signal.SIGTERM, signal.default_int_handler)

    if args.agente:
        try:
            Agente(mc.nome_host(args.agente)).rodar()
        except KeyboardInterrupt:
            pass
    elif args.grupo:
        manual(args.grupo, args.nivel)
    else:
        ap.print_help()
        sys.exit(2)


if __name__ == "__main__":
    main()
