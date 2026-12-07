#!/usr/bin/env python3
"""
Emissor multicast, para demonstração manual.

  h1 python3 mcast_sender.py 239.1.1.1
  h1 python3 mcast_sender.py 239.1.1.1 --pacotes 60 --intervalo 0.5

Alterna as camadas 0 (base), 1 (média) e 2 (alta). Apenas biblioteca padrão.
"""

import argparse
import socket
import time

import mcast_common as mc


def main():
    ap = argparse.ArgumentParser(description="Emissor multicast.")
    ap.add_argument("grupo", help="ex.: %s" % mc.GRUPO_A)
    ap.add_argument("--pacotes", type=int, default=30)
    ap.add_argument("--intervalo", type=float, default=0.3,
                    help="segundos entre pacotes")
    ap.add_argument("--ttl", type=int, default=mc.TTL)
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    mc.preparar_envio(sock, mc.ip_local(), args.ttl)
    rodada = "manual-%d" % int(time.time())
    try:
        for seq in range(args.pacotes):
            camada = seq % 3
            mc.enviar_dados(sock, args.grupo, camada, rodada, seq)
            print("enviado   seq=%-3d camada=%d grupo=%s" % (seq, camada, args.grupo),
                  flush=True)
            time.sleep(args.intervalo)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
