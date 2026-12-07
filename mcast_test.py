#!/usr/bin/env python3
"""
Testes automáticos do multicast com inscrição dinâmica.

Pré-requisito: um agente (mcast_receiver.py --agente hN) em cada um dos
quatro hosts. Depois, em H1:

  h1 python3 mcast_test.py

Ou, para fazer tudo de uma vez, no CLI do Mininet:  source testes.txt

Cada teste compara o que o switch entregou em CADA host (inclusive nos que
não deveriam receber nada). O relatório fica em mcast_obs/relatorio.txt.

Precisa de root. Apenas biblioteca padrão.
"""

import os
import select
import socket
import struct
import sys
import threading
import time

import mcast_common as mc

N = 10                 # pacotes por camada em cada medição
ESPERA_IGMP = 0.4      # tempo para o switch processar Join/Leave/nível
ESPERA_ENTREGA = 0.4
TODAS = (0, 1, 2)
RECEPTORES = ("h2", "h3", "h4")


class Testes:

    def __init__(self):
        self.linhas = []
        self.total = 0
        self.aprovados = 0
        self.contador = 0
        self.ip = mc.HOST_IP["h1"]
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        mc.preparar_envio(self.sock, self.ip)

    # --- saída -----------------------------------------------------------

    def log(self, texto=""):
        print(texto, flush=True)
        self.linhas.append(texto)

    def titulo(self, texto):
        self.log("\n--- %s ---" % texto)

    def checar(self, nome, problemas):
        self.total += 1
        self.aprovados += not problemas
        self.log("[%s] %s" % ("FAIL" if problemas else "PASS", nome))
        for p in problemas:
            self.log("       -> %s" % p)

    # --- controle dos agentes --------------------------------------------

    def comando(self, host, acao, **extra):
        self.contador += 1
        ident = "%d-%d" % (time.time_ns(), self.contador)
        cmd = dict(id=ident, acao=acao, **extra)
        mc.salvar_json(os.path.join(mc.DIR_OBS, "cmd_%s.json" % host), cmd)
        arq_ack = os.path.join(mc.DIR_OBS, "ack_%s.json" % host)
        limite = time.time() + 3
        while time.time() < limite:
            ack = mc.ler_json(arq_ack)
            if ack and ack.get("id") == ident:
                if "erro" in ack:
                    raise RuntimeError("%s: %s" % (host, ack["erro"]))
                return ack
            time.sleep(0.02)
        raise RuntimeError(
            "o agente de %s não respondeu. Ele está rodando? (ver testes.txt)" % host)

    def reset(self):
        for h in mc.HOSTS:
            self.comando(h, "reset")
        time.sleep(ESPERA_IGMP)

    def entrar(self, host, grupo, nivel=None):
        self.comando(host, "entrar", grupo=grupo)
        time.sleep(ESPERA_IGMP)
        if nivel is not None:
            self.nivel(host, grupo, nivel)

    def sair(self, host, grupo):
        self.comando(host, "sair", grupo=grupo)
        time.sleep(ESPERA_IGMP)

    def nivel(self, host, grupo, nivel):
        self.comando(host, "nivel", grupo=grupo, nivel=nivel)
        time.sleep(ESPERA_IGMP)

    def coletar(self):
        return {h: self.comando(h, "coletar") for h in mc.HOSTS}

    # --- tráfego e verificação -------------------------------------------

    def transmitir(self, grupo, camadas=(0,), ttl=mc.TTL):
        """Envia N pacotes de cada camada e retorna o id da rodada."""
        self.contador += 1
        rodada = "r%d-%d" % (self.contador, time.time_ns())
        mc.preparar_envio(self.sock, self.ip, ttl)
        seq = 0
        for _ in range(N):
            for camada in camadas:
                mc.enviar_dados(self.sock, grupo, camada, rodada, seq)
                seq += 1
                time.sleep(0.005)
        mc.preparar_envio(self.sock, self.ip)
        time.sleep(ESPERA_ENTREGA)
        return rodada

    def medir(self, nome, grupo, esperado, camadas=(0,), ttl=mc.TTL):
        """esperado: {host: camadas que ele deve receber}. Ausente = nada."""
        rodada = self.transmitir(grupo, camadas, ttl)
        obs = self.coletar()
        problemas = []
        resumo = []
        for h in mc.HOSTS:
            querido = {c: N for c in esperado.get(h, ())}
            for origem in ("rede", "app"):
                contagem = {}
                for p in obs[h][origem]:
                    if p.get("rodada") == rodada:
                        contagem[p["camada"]] = contagem.get(p["camada"], 0) + 1
                if origem == "rede":
                    resumo.append("%s=%d" % (h, sum(contagem.values())))
                if contagem != querido:
                    problemas.append("%s (%s): esperado %s, recebido %s (camada: pacotes)"
                                     % (h, origem, querido or "nada", contagem or "nada"))
        self.checar(nome, problemas)
        self.log("       pacotes entregues pelo switch: %s" % "  ".join(resumo))
        return rodada, obs

    # --- unicast ---------------------------------------------------------

    def ping(self, destino):
        """Echo ICMP. Retorna o TTL da resposta, ou None."""
        ident = os.getpid() & 0xFFFF
        corpo = b"mcast-ping"
        msg = struct.pack("!BBHHH", 8, 0, 0, ident, 1) + corpo
        msg = struct.pack("!BBHHH", 8, 0, mc.checksum(msg), ident, 1) + corpo
        with socket.socket(socket.AF_INET, socket.SOCK_RAW,
                           socket.IPPROTO_ICMP) as s:
            s.sendto(msg, (destino, 0))
            limite = time.time() + 1.5
            while time.time() < limite:
                if not select.select([s], [], [], 0.1)[0]:
                    continue
                pkt, origem = s.recvfrom(65535)
                ihl = (pkt[0] & 0x0F) * 4
                tipo, _, _, rid, _ = struct.unpack("!BBHHH", pkt[ihl:ihl + 8])
                if origem[0] == destino and tipo == 0 and rid == ident:
                    return pkt[8]
        return None

    def teste_unicast(self):
        self.titulo("Unicast (base do trabalho 1, sem o filtro de ICMP)")
        problemas = []
        for h in RECEPTORES:
            ttl = self.ping(mc.HOST_IP[h])
            if ttl is None:
                problemas.append("%s não respondeu ao ping" % h)
            elif ttl != 63:
                problemas.append("%s: TTL da resposta %d, esperado 63" % (h, ttl))
        self.checar("Ping de H1 para H2, H3 e H4, com TTL decrementado", problemas)

        problemas = []
        for h in RECEPTORES:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(1.5)
                s.sendto(b"eco", (mc.HOST_IP[h], mc.PORTA_ECO))
                try:
                    if s.recv(100) != b"eco":
                        problemas.append("%s: resposta diferente" % h)
                except socket.timeout:
                    problemas.append("%s: sem resposta UDP" % h)
        self.checar("UDP unicast de ida e volta", problemas)

    # --- inscrição -------------------------------------------------------

    def teste_inscricao(self):
        self.titulo("Inscrição dinâmica (IGMPv2)")
        a, b = mc.GRUPO_A, mc.GRUPO_B

        self.reset()
        self.medir("Grupo sem membros: ninguém recebe", a, {})

        self.entrar("h2", a)
        self.entrar("h3", a)
        rodada, obs = self.medir("Só os inscritos (H2 e H3) recebem; H4 não", a,
                                 {"h2": (0,), "h3": (0,)})

        problemas = []
        for h in ("h2", "h3"):
            pkts = [p for p in obs[h]["rede"] if p.get("rodada") == rodada]
            mac = "08:00:00:00:0%s:00" % h[1]
            if not pkts:
                problemas.append("%s: nenhum pacote para inspecionar" % h)
            elif any(p["ttl"] != mc.TTL - 1 or p["mac_origem"] != mac for p in pkts):
                problemas.append("%s: TTL %d e MAC %s (esperado %d e %s)"
                                 % (h, pkts[0]["ttl"], pkts[0]["mac_origem"],
                                    mc.TTL - 1, mac))
        self.checar("Cada cópia sai com TTL decrementado e MAC do switch", problemas)

        vazou = ["%s recebeu %d mensagens IGMP de outros hosts" % (h, len(obs[h]["igmp"]))
                 for h in mc.HOSTS if obs[h]["igmp"]]
        self.checar("Mensagens IGMP são consumidas pelo switch", vazou)

        self.reset()
        self.entrar("h1", a)
        self.entrar("h2", a)
        self.medir("Emissor inscrito (H1) não recebe a própria cópia", a, {"h2": (0,)})

        self.reset()
        self.entrar("h2", a)
        self.entrar("h3", b)
        self.entrar("h4", a)
        self.entrar("h4", b)
        self.medir("Dois grupos: tráfego do grupo A", a, {"h2": (0,), "h4": (0,)})
        self.medir("Dois grupos: tráfego do grupo B", b, {"h3": (0,), "h4": (0,)})

        self.reset()
        self.entrar("h2", mc.GRUPO_NAO_CADASTRADO)
        self.medir("Grupo não cadastrado no switch é descartado",
                   mc.GRUPO_NAO_CADASTRADO, {})

        self.reset()
        self.entrar("h2", a)
        self.entrar("h3", a)
        self.sair("h2", a)
        self.sair("h3", a)
        self.medir("Depois que todos saem, o grupo volta a não ter destino", a, {})

    def teste_descartes(self):
        self.titulo("Tráfego multicast que deve ser descartado")
        a = mc.GRUPO_A
        self.reset()
        self.entrar("h2", a)

        marca = os.urandom(8)
        msg = struct.pack("!BBHHH", 8, 0, 0, 1, 1) + marca
        msg = struct.pack("!BBHHH", 8, 0, mc.checksum(msg), 1, 1) + marca
        with socket.socket(socket.AF_INET, socket.SOCK_RAW,
                           socket.IPPROTO_ICMP) as s:
            mc.preparar_envio(s, self.ip)
            for _ in range(3):
                s.sendto(msg, (a, 0))
        time.sleep(ESPERA_ENTREGA)
        obs = self.coletar()
        problemas = ["%s recebeu o ICMP" % h for h in mc.HOSTS
                     if any(marca.hex() in p.get("bruto", "") for p in obs[h]["rede"])]
        self.checar("ICMP para um grupo é descartado", problemas)

        self.medir("TTL 1 não é replicado", a, {}, ttl=1)
        self.medir("Controle: o mesmo grupo com TTL normal chega em H2", a,
                   {"h2": (0,)})

    # --- mudança durante a transmissão ------------------------------------

    def teste_em_transmissao(self):
        self.titulo("Entrada e saída durante a transmissão")
        a = mc.GRUPO_A
        self.reset()
        self.entrar("h2", a)

        rodada = "fluxo-%d" % time.time_ns()
        enviados = [0]
        parar = threading.Event()

        def fluxo():
            while not parar.is_set():
                mc.enviar_dados(self.sock, a, 0, rodada, enviados[0])
                enviados[0] += 1
                time.sleep(0.05)

        t = threading.Thread(target=fluxo)
        t.start()
        try:
            time.sleep(1.0)
            antes_join = enviados[0]
            self.comando("h4", "entrar", grupo=a)
            depois_join = enviados[0]
            time.sleep(1.0)
            antes_leave = enviados[0]
            self.comando("h2", "sair", grupo=a)
            depois_leave = enviados[0]
            time.sleep(1.0)
        finally:
            parar.set()
            t.join()
        time.sleep(ESPERA_ENTREGA)
        obs = self.coletar()
        seqs = {h: sorted(p["seq"] for p in obs[h]["rede"] if p.get("rodada") == rodada)
                for h in mc.HOSTS}
        total = enviados[0]
        folga = 6  # 300 ms para o IGMP chegar ao switch

        problemas = []
        if any(s < antes_join for s in seqs["h4"]):
            problemas.append("H4 recebeu pacotes antes de entrar")
        faltam = set(range(depois_join + folga, total)) - set(seqs["h4"])
        if faltam:
            problemas.append("H4 não recebeu %d pacotes depois de entrar" % len(faltam))
        self.checar("H4 entra no meio: passa a receber só a partir do Join", problemas)
        self.log("       H4 pediu Join no pacote %d e recebeu do %s ao %s (de 0 a %d)"
                 % (antes_join, seqs["h4"][0] if seqs["h4"] else "-",
                    seqs["h4"][-1] if seqs["h4"] else "-", total - 1))

        problemas = []
        faltam = set(range(0, antes_leave)) - set(seqs["h2"])
        if faltam:
            problemas.append("H2 perdeu %d pacotes enquanto era membro" % len(faltam))
        if any(s >= depois_leave + folga for s in seqs["h2"]):
            problemas.append("H2 continuou recebendo depois do Leave")
        self.checar("H2 sai no meio: para de receber após o Leave", problemas)
        self.log("       H2 pediu Leave no pacote %d e o último recebido foi o %s"
                 % (antes_leave, seqs["h2"][-1] if seqs["h2"] else "-"))

        self.checar("H3, que nunca entrou, não recebeu nada",
                    ["H3 recebeu %d pacotes" % len(seqs["h3"])] if seqs["h3"] else [])

    # --- níveis de qualidade ----------------------------------------------

    def teste_niveis(self):
        self.titulo("Níveis de qualidade por receptor")
        a, b = mc.GRUPO_A, mc.GRUPO_B

        self.reset()
        self.entrar("h2", a, nivel=0)
        self.entrar("h3", a, nivel=1)
        self.entrar("h4", a, nivel=2)
        base = {"h2": (0,), "h3": (0, 1), "h4": TODAS}
        self.medir("H2 só a base, H3 até a média, H4 todas", a, base, camadas=TODAS)

        self.comando("h2", "join_repetido", grupo=a)
        self.comando("h3", "join_repetido", grupo=a)
        time.sleep(ESPERA_IGMP)
        self.medir("Join repetido não apaga o nível escolhido", a, base, camadas=TODAS)

        self.nivel("h2", a, 2)
        self.nivel("h4", a, 0)
        self.medir("Troca de nível em tempo real (H2 sobe, H4 desce)", a,
                   {"h2": TODAS, "h3": (0, 1), "h4": (0,)}, camadas=TODAS)

        self.nivel("h3", a, 7)
        self.medir("Nível inválido (7) é ignorado", a,
                   {"h2": TODAS, "h3": (0, 1), "h4": (0,)}, camadas=TODAS)

        self.sair("h4", a)
        self.entrar("h4", a)
        self.medir("Sair e entrar de novo volta a receber todas as camadas", a,
                   {"h2": TODAS, "h3": (0, 1), "h4": TODAS}, camadas=TODAS)

        self.reset()
        self.entrar("h2", a, nivel=0)
        self.entrar("h2", b)
        self.medir("Nível vale por grupo: no grupo A, H2 só recebe a base", a,
                   {"h2": (0,)}, camadas=TODAS)
        self.medir("Nível vale por grupo: no grupo B, H2 recebe todas", b,
                   {"h2": TODAS}, camadas=TODAS)

    def rodar(self):
        os.makedirs(mc.DIR_OBS, exist_ok=True)
        self.log("=== TESTES DO MULTICAST EM P4 (%s) ===" % time.strftime("%d/%m/%Y %H:%M:%S"))
        try:
            self.reset()
            self.teste_unicast()
            self.teste_inscricao()
            self.teste_descartes()
            self.teste_em_transmissao()
            self.teste_niveis()
            self.reset()
        except (RuntimeError, OSError) as exc:
            self.checar("Execução interrompida", [str(exc)])
        self.log("\nRESULTADO: %d/%d testes aprovados" % (self.aprovados, self.total))
        with open(os.path.join(mc.DIR_OBS, "relatorio.txt"), "w") as f:
            f.write("\n".join(self.linhas) + "\n")
        return self.aprovados == self.total


if __name__ == "__main__":
    sys.exit(0 if Testes().rodar() else 1)
