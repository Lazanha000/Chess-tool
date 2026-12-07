"""Pré-análise: deixa a melhor jogada pronta ANTES de o lance acontecer, para o destaque aparecer na hora.

Como funciona:
- Um segundo Stockfish, em segundo plano, aproveita o tempo em que você (ou o adversário) está pensando.
- Para a posição atual, ele analisa as posições que resultam dos 3 lances mais prováveis (o lance que o Stockfish
  recomenda e as 2 melhores alternativas), na ordem do mais provável para o menos provável.
- Cada análise é IDÊNTICA à do programa principal: mesmo tempo (TEMPO), mesma força (Elo), mesma função. A qualidade
  do motor não muda em nada; só que o cálculo acontece antes, e não depois do lance.
- Quando o lance acontece e a posição já foi analisada, o resultado sai do cache na hora. Se o lance foi outro, o
  programa principal analisa normalmente, como sempre fez.
- Se a posição pedida já está sendo calculada aqui, o programa principal espera o resto em vez de recomeçar.

Este arquivo é opcional: se faltar ou der erro, o xadrez_ao_vivo.py funciona exatamente como antes.
"""
import os
import signal
import threading
import time


def _matar(m):
    """Encerra de vez o processo do Stockfish (mesmo travado) sem travar quem chamou."""
    if m is None:
        return
    try:
        os.kill(m.transport.get_pid(), signal.SIGTERM)
    except Exception:
        pass

    def fechar():
        try:
            m.close()
        except Exception:
            pass
    threading.Thread(target=fechar, daemon=True).start()


class Pre:
    def __init__(self, caminho, chess, cache, S, tempo, calcular, andamento, alternativas=2):
        """caminho: stockfish.exe | chess: o módulo python-chess | cache: o cache de análises do programa |
        S: o estado do programa (de onde vem a força do motor) | tempo: o mesmo TEMPO do motor principal |
        calcular(motor, pos): a mesma análise do programa principal | andamento: análises em curso (dict)."""
        self.caminho, self.chess, self.cache, self.S = caminho, chess, cache, S
        self.tempo, self.calcular, self.andamento, self.alternativas = tempo, calcular, andamento, alternativas
        self.pedido = None
        self.ev = threading.Event()
        self.aplicado = None  # força (Elo) já aplicada neste motor
        self.motor, self.inicio, self.reabrir = None, None, False
        threading.Thread(target=self._rodar, daemon=True).start()

    # -- usado pelo programa principal (não espera nada)
    def alvo(self, pos, a):
        """Avisa que a posição 'pos' (já analisada em 'a') está na tela: pré-analisa o que pode vir depois."""
        try:
            self.pedido = (pos.copy(), a, self.cache.epoca)
            self.ev.set()
        except Exception:
            pass

    def reiniciar(self):
        """Derruba o Stockfish da pré-análise; ele é aberto de novo no próximo pedido."""
        self.reabrir = True
        _matar(self.motor)

    def destravar(self, limite):
        """Se uma análise está demorando mais que 'limite' segundos, o motor travou: derruba o processo."""
        if self.inicio and time.time() - self.inicio > limite:
            self.inicio = None
            self.reiniciar()

    # -- internos
    def _rodar(self):
        motor = None
        while True:
            self.ev.wait()
            self.ev.clear()
            ped = self.pedido
            if not ped:
                continue
            if self.reabrir:
                self.reabrir = False
                try:
                    motor.close()
                except Exception:
                    pass
                motor = self.motor = None
            try:
                if motor is None:
                    motor = self.motor = self.chess.engine.SimpleEngine.popen_uci(self.caminho, timeout=6)
                    self.aplicado = None
                self.inicio = time.time()
                self._tratar(motor, *ped)
                self.inicio = None
            except Exception:
                self.inicio = None  # nunca atrapalha o programa principal: recomeça o motor e tenta no próximo pedido
                try:
                    motor.close()
                except Exception:
                    pass
                motor = self.motor = None
                time.sleep(1)

    def _novo(self, ep):
        """True se chegou um pedido mais novo, ou se o cache foi esvaziado (nova partida, força do motor trocada...)."""
        return self.ev.is_set() or self.cache.epoca != ep

    def _forca(self, motor):
        """Deixa este motor com a mesma força do principal (a escolhida no painel). Devolve o Elo usado."""
        elo, mx = self.S.get("elo"), self.S.get("elo_max")
        if elo is not None and elo != self.aplicado:
            if mx and elo >= mx:
                motor.configure({"UCI_LimitStrength": False})
            else:
                motor.configure({"UCI_LimitStrength": True, "UCI_Elo": elo})
            self.aplicado = elo
        return elo

    def _guardar(self, motor, p, ep):
        """Analisa a posição 'p' (se ainda não foi) e guarda no cache, exatamente como o programa principal faria."""
        k = p.epd()
        if k in self.cache or k in self.andamento or p.is_game_over():
            return
        ev = threading.Event()
        self.andamento[k] = ev
        try:
            elo = self._forca(motor)
            d = self.calcular(motor, p)
            if d is not None and self.cache.epoca == ep and self.S.get("elo") == elo:  # resultado velho não entra
                self.cache.setdefault(k, d)
        finally:
            self.andamento.pop(k, None)
            ev.set()  # quem estiver esperando esta análise pode seguir

    def _tratar(self, motor, pos, a, ep):
        chess = self.chess

        def depois(uci):
            p = pos.copy()
            p.push(chess.Move.from_uci(uci))
            return p
        self._guardar(motor, depois(a["uci"]), ep)  # 1º: o lance que o Stockfish recomenda (o mais provável)
        if self.alternativas < 1 or self._novo(ep):
            return
        self._forca(motor)
        infos = motor.analyse(pos, chess.engine.Limit(time=self.tempo), multipv=self.alternativas + 1)
        if isinstance(infos, dict):
            infos = [infos]
        vistos = {a["uci"]}
        for info in infos:  # depois: as melhores alternativas
            pv = info.get("pv")
            if not pv or pv[0].uci() in vistos:
                continue
            vistos.add(pv[0].uci())
            if self._novo(ep):
                return
            self._guardar(motor, depois(pv[0].uci()), ep)
