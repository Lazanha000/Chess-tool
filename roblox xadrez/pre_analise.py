"""Pré-análise: deixa a melhor jogada pronta ANTES de o lance acontecer."""

import os
import signal
import threading
import time


def _matar(m):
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
        self.caminho, self.chess, self.cache, self.S = caminho, chess, cache, S
        self.tempo, self.calcular, self.andamento, self.alternativas = tempo, calcular, andamento, alternativas
        self.pedido = None
        self.ev = threading.Event()
        self.aplicado = None
        self.motor, self.inicio, self.reabrir = None, None, False
        threading.Thread(target=self._rodar, daemon=True).start()

    def alvo(self, pos, a):
        try:
            self.pedido = (pos.copy(), a, self.cache.epoca)
            self.ev.set()
        except Exception:
            pass

    def reiniciar(self):
        self.reabrir = True
        _matar(self.motor)

    def destravar(self, limite):
        if self.inicio and time.time() - self.inicio > limite:
            self.inicio = None
            self.reiniciar()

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
                self.inicio = None
                try:
                    motor.close()
                except Exception:
                    pass
                motor = self.motor = None
                time.sleep(1)

    def _novo(self, ep):
        return self.ev.is_set() or self.cache.epoca != ep

    def _forca(self, motor):
        elo, mx = self.S.get("elo"), self.S.get("elo_max")
        if elo is not None and elo != self.aplicado:
            if mx and elo >= mx:
                motor.configure({"UCI_LimitStrength": False})
            else:
                motor.configure({"UCI_LimitStrength": True, "UCI_Elo": elo})
            self.aplicado = elo
        return elo

    def _guardar(self, motor, p, ep):
        k = p.epd()
        if k in self.cache or k in self.andamento or p.is_game_over():
            return
        ev = threading.Event()
        self.andamento[k] = ev
        try:
            elo = self._forca(motor)
            d = self.calcular(motor, p)
            if d is not None and self.cache.epoca == ep and self.S.get("elo") == elo:
                self.cache.setdefault(k, d)
        finally:
            self.andamento.pop(k, None)
            ev.set()

    def _tratar(self, motor, pos, a, ep):
        chess = self.chess

        def depois(uci):
            p = pos.copy()
            p.push(chess.Move.from_uci(uci))
            return p

        self._guardar(motor, depois(a["uci"]), ep)
        if self.alternativas < 1 or self._novo(ep):
            return
        self._forca(motor)
        infos = motor.analyse(pos, chess.engine.Limit(time=self.tempo), multipv=self.alternativas + 1)
        if isinstance(infos, dict):
            infos = [infos]
        vistos = {a["uci"]}
        for info in infos:
            pv = info.get("pv")
            if not pv or pv[0].uci() in vistos:
                continue
            vistos.add(pv[0].uci())
            if self._novo(ep):
                return
            self._guardar(motor, depois(pv[0].uci()), ep)
