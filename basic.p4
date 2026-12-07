// SPDX-FileCopyrightText: 2018 Nate Foster
// SPDX-License-Identifier: Apache-2.0
/* -*- P4_16 -*- */
/*
 * Trabalho final: multicast com inscrição dinâmica e níveis de qualidade.
 *
 * Base: basic_trabalho1.p4 (encaminhamento IPv4), sem o filtro de ICMP.
 *
 *   Unicast IPv4        -> ipv4_lpm (decrementa o TTL)
 *   IGMPv2 Join/Leave   -> atualiza os membros do grupo; não é repassado
 *   UDP porta 5001      -> pedido de nível de qualidade; não é repassado
 *   UDP para um grupo   -> replicado só para as portas que devem receber
 *   Outro multicast     -> descartado
 */
#include <core.p4>
#include <v1model.p4>

const bit<16> TYPE_IPV4 = 0x800;

const bit<8>  PROTO_IGMP     = 2;
const bit<8>  PROTO_UDP      = 17;
const bit<8>  IGMP_V2_REPORT = 0x16;     // Join
const bit<8>  IGMP_V2_LEAVE  = 0x17;     // Leave

const bit<16> PORTA_DADOS = 5000;        // 1º byte do payload = camada
const bit<16> PORTA_NIVEL = 5001;        // 1º byte do payload = nível pedido

// Grupo de replicação do BMv2 (s1-runtime.json): portas 1 a 4.
const bit<16> GRUPO_REPLICACAO = 1;

#define MAX_GRUPOS 16

typedef bit<9>  egressSpec_t;
typedef bit<48> macAddr_t;
typedef bit<32> ip4Addr_t;

/*************************************************************************
*********************** H E A D E R S  ***********************************
*************************************************************************/

header ethernet_t {
    macAddr_t dstAddr;
    macAddr_t srcAddr;
    bit<16>   etherType;
}

header ipv4_t {
    bit<4>    version;
    bit<4>    ihl;
    bit<8>    diffserv;
    bit<16>   totalLen;
    bit<16>   identification;
    bit<3>    flags;
    bit<13>   fragOffset;
    bit<8>    ttl;
    bit<8>    protocol;
    bit<16>   hdrChecksum;
    ip4Addr_t srcAddr;
    ip4Addr_t dstAddr;
}

// O Linux envia IGMP com a opção Router Alert (4 bytes, ihl = 6).
header ipv4_opt_t {
    bit<32> valor;
}

header igmp_t {
    bit<8>    tipo;
    bit<8>    tempoMaxResp;
    bit<16>   checksum;
    ip4Addr_t grupo;
}

header udp_t {
    bit<16> srcPort;
    bit<16> dstPort;
    bit<16> length;
    bit<16> checksum;
}

// 1º byte do payload nas portas 5000 (camada) e 5001 (nível).
header app_t {
    bit<8> valor;
}

struct metadata {
    ip4Addr_t grupo;      // grupo consultado em grupos_multicast
    bit<32>   indice;     // posição do grupo nos registradores
    bit<8>    portas;     // máscara das portas que recebem (bit 0 = porta 1)
    bit<1>    replicado;  // 1 = pacote enviado ao grupo de replicação
}

struct headers {
    ethernet_t ethernet;
    ipv4_t     ipv4;
    ipv4_opt_t ipv4_opt;
    igmp_t     igmp;
    udp_t      udp;
    app_t      app;
}

/*************************************************************************
*********************** P A R S E R  *************************************
*************************************************************************/

parser MyParser(packet_in packet,
                out headers hdr,
                inout metadata meta,
                inout standard_metadata_t standard_metadata) {

    state start {
        transition parse_ethernet;
    }

    state parse_ethernet {
        packet.extract(hdr.ethernet);
        transition select(hdr.ethernet.etherType) {
            TYPE_IPV4: parse_ipv4;
            default: accept;
        }
    }

    state parse_ipv4 {
        packet.extract(hdr.ipv4);
        transition select(hdr.ipv4.ihl) {
            5: parse_l4;
            6: parse_ipv4_opt;
            default: accept;
        }
    }

    state parse_ipv4_opt {
        packet.extract(hdr.ipv4_opt);
        transition parse_l4;
    }

    // Só o primeiro fragmento tem cabeçalho L4.
    state parse_l4 {
        transition select(hdr.ipv4.fragOffset, hdr.ipv4.protocol) {
            (0, PROTO_IGMP): parse_igmp;
            (0, PROTO_UDP):  parse_udp;
            default: accept;
        }
    }

    state parse_igmp {
        packet.extract(hdr.igmp);
        transition accept;
    }

    state parse_udp {
        packet.extract(hdr.udp);
        transition select(hdr.udp.dstPort) {
            PORTA_DADOS: parse_app;
            PORTA_NIVEL: parse_app;
            default: accept;
        }
    }

    state parse_app {
        packet.extract(hdr.app);
        transition accept;
    }
}

/*************************************************************************
************   C H E C K S U M    V E R I F I C A T I O N   *************
*************************************************************************/

control MyVerifyChecksum(inout headers hdr, inout metadata meta) {
    apply {  }
}

/*************************************************************************
**************  I N G R E S S   P R O C E S S I N G   *******************
*************************************************************************/

control MyIngress(inout headers hdr,
                  inout metadata meta,
                  inout standard_metadata_t standard_metadata) {

    // Uma máscara de 8 portas por grupo.
    register<bit<8>>(MAX_GRUPOS) membros;      // quem enviou Join
    register<bit<8>>(MAX_GRUPOS) bloqueio_c1;  // quem NÃO quer a camada 1
    register<bit<8>>(MAX_GRUPOS) bloqueio_c2;  // quem NÃO quer a camada 2

    action drop() {
        mark_to_drop(standard_metadata);
    }

    action ipv4_forward(macAddr_t dstAddr, egressSpec_t port) {
        standard_metadata.egress_spec = port;
        hdr.ethernet.srcAddr = hdr.ethernet.dstAddr;
        hdr.ethernet.dstAddr = dstAddr;
        hdr.ipv4.ttl = hdr.ipv4.ttl - 1;
    }

    table ipv4_lpm {
        key = {
            hdr.ipv4.dstAddr: lpm;
        }
        actions = {
            ipv4_forward;
            drop;
            NoAction;
        }
        size = 1024;
        default_action = drop();
    }

    action usar_grupo(bit<32> indice) {
        meta.indice = indice;
    }

    // Grupos aceitos pelo switch e a posição de cada um nos registradores.
    table grupos_multicast {
        key = {
            meta.grupo: exact;
        }
        actions = {
            usar_grupo;
            NoAction;
        }
        size = MAX_GRUPOS;
        default_action = NoAction();
    }

    apply {
        bit<8> porta_entrada = 0;   // máscara da porta de entrada
        bit<8> mascara       = 0;
        bit<8> bloqueio      = 0;
        bit<8> camada        = 0;

        if (!hdr.ipv4.isValid() || hdr.ipv4.ihl < 5 || hdr.ipv4.ihl > 6) {
            drop();
        }
        else if (hdr.ipv4.dstAddr[31:28] != 4w0xE) {
            /* ============================ UNICAST ============================ */
            if (hdr.ipv4.ttl > 1) {
                ipv4_lpm.apply();
            } else {
                drop();
            }
        }
        else {
            /* ============================ MULTICAST ========================== */
            porta_entrada = 8w1 << (bit<8>)(standard_metadata.ingress_port - 9w1);

            // No IGMP o grupo vai no cabeçalho (o Leave é enviado a 224.0.0.2).
            meta.grupo = hdr.ipv4.dstAddr;
            if (hdr.igmp.isValid()) {
                meta.grupo = hdr.igmp.grupo;
            }

            // Aplicada uma única vez: o BMv2 não aceita a mesma tabela em dois pontos.
            if (!grupos_multicast.apply().hit) {
                drop();
            }
            else if (hdr.igmp.isValid()) {
                /* ---- inscrição: IGMPv2 é consumido pelo switch ---- */
                if (hdr.igmp.tipo == IGMP_V2_REPORT) {
                    membros.read(mascara, meta.indice);
                    membros.write(meta.indice, mascara | porta_entrada);
                }
                else if (hdr.igmp.tipo == IGMP_V2_LEAVE) {
                    membros.read(mascara, meta.indice);
                    membros.write(meta.indice, mascara & ~porta_entrada);
                    // Sair do grupo também esquece o nível escolhido.
                    bloqueio_c1.read(mascara, meta.indice);
                    bloqueio_c1.write(meta.indice, mascara & ~porta_entrada);
                    bloqueio_c2.read(mascara, meta.indice);
                    bloqueio_c2.write(meta.indice, mascara & ~porta_entrada);
                }
                drop();
            }
            else if (!hdr.udp.isValid()) {
                drop();
            }
            else if (hdr.udp.dstPort == PORTA_NIVEL) {
                /* ---- nível de qualidade: 0, 1 ou 2 ---- */
                if (hdr.app.isValid() && hdr.app.valor <= 2) {
                    bloqueio_c1.read(mascara, meta.indice);
                    if (hdr.app.valor < 1) {
                        mascara = mascara | porta_entrada;
                    } else {
                        mascara = mascara & ~porta_entrada;
                    }
                    bloqueio_c1.write(meta.indice, mascara);

                    bloqueio_c2.read(mascara, meta.indice);
                    if (hdr.app.valor < 2) {
                        mascara = mascara | porta_entrada;
                    } else {
                        mascara = mascara & ~porta_entrada;
                    }
                    bloqueio_c2.write(meta.indice, mascara);
                }
                drop();
            }
            else if (hdr.ipv4.ttl <= 1) {
                drop();
            }
            else {
                /* ---- dados: decide quem recebe esta camada ---- */
                if (hdr.udp.dstPort == PORTA_DADOS && hdr.app.isValid()) {
                    camada = hdr.app.valor;
                }
                membros.read(mascara, meta.indice);
                if (camada == 1) {
                    bloqueio_c1.read(bloqueio, meta.indice);
                } else if (camada >= 2) {
                    bloqueio_c2.read(bloqueio, meta.indice);
                }
                // O emissor nunca recebe a própria cópia.
                mascara = mascara & ~bloqueio & ~porta_entrada;

                if (mascara == 0) {
                    drop();   // ninguém quer: nem replica
                } else {
                    meta.portas = mascara;
                    meta.replicado = 1;
                    standard_metadata.mcast_grp = GRUPO_REPLICACAO;
                    hdr.ipv4.ttl = hdr.ipv4.ttl - 1;
                }
            }
        }
    }
}

/*************************************************************************
****************  E G R E S S   P R O C E S S I N G   *******************
* Executado uma vez para cada cópia criada pela replicação.              *
*************************************************************************/

control MyEgress(inout headers hdr,
                 inout metadata meta,
                 inout standard_metadata_t standard_metadata) {

    // Estatísticas por porta (índice = número da porta), para demonstração.
    register<bit<32>>(16) copias_entregues;
    register<bit<32>>(16) copias_podadas;

    apply {
        bit<8>  porta_saida = 0;
        bit<32> total       = 0;
        bit<32> porta       = 0;

        if (meta.replicado == 1) {
            porta = (bit<32>)standard_metadata.egress_port;
            porta_saida = 8w1 << (bit<8>)(standard_metadata.egress_port - 9w1);

            if ((meta.portas & porta_saida) == 0) {
                copias_podadas.read(total, porta);
                copias_podadas.write(porta, total + 1);
                mark_to_drop(standard_metadata);
            } else {
                copias_entregues.read(total, porta);
                copias_entregues.write(porta, total + 1);
                // MAC de origem passa a ser o do switch nesta porta (08:00:00:00:0P:00).
                hdr.ethernet.srcAddr = 48w0x080000000000 |
                    ((bit<48>)standard_metadata.egress_port << 8);
            }
        }
    }
}

/*************************************************************************
*************   C H E C K S U M    C O M P U T A T I O N   **************
*************************************************************************/

control MyComputeChecksum(inout headers hdr, inout metadata meta) {
    apply {
        update_checksum(
            hdr.ipv4.isValid() && !hdr.ipv4_opt.isValid(),
            { hdr.ipv4.version,
              hdr.ipv4.ihl,
              hdr.ipv4.diffserv,
              hdr.ipv4.totalLen,
              hdr.ipv4.identification,
              hdr.ipv4.flags,
              hdr.ipv4.fragOffset,
              hdr.ipv4.ttl,
              hdr.ipv4.protocol,
              hdr.ipv4.srcAddr,
              hdr.ipv4.dstAddr },
            hdr.ipv4.hdrChecksum,
            HashAlgorithm.csum16);

        update_checksum(
            hdr.ipv4_opt.isValid(),
            { hdr.ipv4.version,
              hdr.ipv4.ihl,
              hdr.ipv4.diffserv,
              hdr.ipv4.totalLen,
              hdr.ipv4.identification,
              hdr.ipv4.flags,
              hdr.ipv4.fragOffset,
              hdr.ipv4.ttl,
              hdr.ipv4.protocol,
              hdr.ipv4.srcAddr,
              hdr.ipv4.dstAddr,
              hdr.ipv4_opt.valor },
            hdr.ipv4.hdrChecksum,
            HashAlgorithm.csum16);
    }
}

/*************************************************************************
***********************  D E P A R S E R  *******************************
*************************************************************************/

control MyDeparser(packet_out packet, in headers hdr) {
    apply {
        packet.emit(hdr.ethernet);
        packet.emit(hdr.ipv4);
        packet.emit(hdr.ipv4_opt);
        packet.emit(hdr.igmp);
        packet.emit(hdr.udp);
        packet.emit(hdr.app);
    }
}

/*************************************************************************
***********************  S W I T C H  ***********************************
*************************************************************************/

V1Switch(
MyParser(),
MyVerifyChecksum(),
MyIngress(),
MyEgress(),
MyComputeChecksum(),
MyDeparser()
) main;

