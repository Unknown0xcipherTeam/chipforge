#!/usr/bin/env python3
"""
ChipForge — sintetizador chiptune em Python puro.

Lê uma partitura de texto (canais, ondas e notas) e renderiza um WAV
mono de 16 bits. Sem dependências externas.

Formato:

    ; comentário
    bpm 132
    channel lead square 0.22
    channel bass triangle 0.30
    channel drums drums 0.20
    ---
    lead  E5 - G5 - B5 - A5 ...
    bass  E2 - E2 - C2 - C2 ...
    drums K - H - S - H ...

Cada token é um passo de semicolcheia. "-" prolonga a nota anterior.
Em canais tonais use C4, F#3, Bb2 ou R para pausa. Em drums use K, S, H.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "1.0.0"
NOTE_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d)$")
SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
TONAL_WAVES = {"square", "triangle", "saw", "noise"}
ALL_WAVES = TONAL_WAVES | {"drums"}


class ScoreError(Exception):
    """Erro de partitura com linha e detalhe."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"linha {line}: {message}")
        self.line = line


@dataclass
class Channel:
    name: str
    wave: str
    volume: float
    tokens: list[str] = field(default_factory=list)


@dataclass
class Song:
    bpm: float
    channels: list[Channel]
    steps: int


def parse_score(text: str) -> Song:
    bpm = 120.0
    channels: dict[str, Channel] = {}
    order: list[str] = []
    in_pattern = False

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue

        if line == "---":
            in_pattern = True
            continue

        parts = line.split()

        if not in_pattern:
            key = parts[0].lower()

            if key == "bpm":
                if len(parts) != 2:
                    raise ScoreError(lineno, "use: bpm <valor>")
                try:
                    bpm = float(parts[1])
                except ValueError as exc:
                    raise ScoreError(lineno, "bpm inválido") from exc
                if not 30 <= bpm <= 300:
                    raise ScoreError(lineno, "bpm deve ficar entre 30 e 300")
                continue

            if key == "channel":
                if len(parts) != 4:
                    raise ScoreError(lineno, "use: channel <nome> <onda> <volume>")
                name, wave, raw_volume = parts[1], parts[2].lower(), parts[3]
                if name in channels:
                    raise ScoreError(lineno, f"canal duplicado: {name}")
                if wave not in ALL_WAVES:
                    raise ScoreError(lineno, f"onda desconhecida: {wave}")
                try:
                    volume = float(raw_volume)
                except ValueError as exc:
                    raise ScoreError(lineno, "volume inválido") from exc
                if not 0.0 < volume <= 1.0:
                    raise ScoreError(lineno, "volume deve ficar entre 0 e 1")
                channels[name] = Channel(name, wave, volume)
                order.append(name)
                continue

            raise ScoreError(lineno, f"diretiva desconhecida: {parts[0]}")

        name = parts[0]
        if name not in channels:
            raise ScoreError(lineno, f"canal não declarado: {name}")
        if len(parts) < 2:
            raise ScoreError(lineno, f"canal {name} sem passos")
        if channels[name].tokens:
            raise ScoreError(lineno, f"canal {name} declarado duas vezes no padrão")
        channels[name].tokens = parts[1:]

    if not channels:
        raise ScoreError(0, "nenhum canal declarado")
    if not in_pattern:
        raise ScoreError(0, "padrão ausente (use --- antes das notas)")

    for name in order:
        channel = channels[name]
        if not channel.tokens:
            raise ScoreError(0, f"canal {name} sem passos")
        if channel.wave == "drums":
            allowed = {"K", "S", "H", "R", "-", "."}
            for index, token in enumerate(channel.tokens, 1):
                if token not in allowed:
                    raise ScoreError(0, f"canal {name}, passo {index}: token de bateria inválido {token!r}")
        else:
            for index, token in enumerate(channel.tokens, 1):
                if token in ("-", "R", ".", "r"):
                    continue
                if not NOTE_RE.match(token):
                    raise ScoreError(0, f"canal {name}, passo {index}: nota inválida {token!r}")

    lengths = {len(channels[name].tokens) for name in order}
    if len(lengths) != 1:
        detail = ", ".join(f"{name}={len(channels[name].tokens)}" for name in order)
        raise ScoreError(0, f"canais com tamanhos diferentes: {detail}")

    return Song(bpm=bpm, channels=[channels[name] for name in order], steps=lengths.pop())


def note_frequency(token: str) -> float:
    match = NOTE_RE.match(token)
    if not match:
        raise ValueError(f"nota inválida: {token}")
    letter, accidental, raw_octave = match.groups()
    octave = int(raw_octave)
    if not -1 <= octave <= 9:
        raise ValueError(f"oitava fora do intervalo: {token}")

    semitone = SEMITONES[letter.upper()]
    if accidental == "#":
        semitone += 1
    elif accidental == "b":
        semitone -= 1

    midi = (octave + 1) * 12 + semitone
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


class Lfsr:
    """Ruído determinístico de 15 bits, para resultados reproduzíveis."""

    def __init__(self, seed: int) -> None:
        self.state = (seed & 0x7FFF) or 1

    def next(self) -> float:
        bit = (self.state ^ (self.state >> 1)) & 1
        self.state = (self.state >> 1) | (bit << 14)
        return 1.0 if (self.state & 1) else -1.0


def oscillator(wave: str, phase: float) -> float:
    frac = phase - math.floor(phase)
    if wave == "square":
        return 1.0 if frac < 0.5 else -1.0
    if wave == "triangle":
        return 4.0 * abs(frac - 0.5) - 1.0
    if wave == "saw":
        return 2.0 * frac - 1.0
    raise ValueError(f"onda não tonal: {wave}")


def envelope(t: float, duration: float) -> float:
    attack = 0.006
    release = 0.012
    if t < attack:
        value = t / attack
    else:
        value = math.exp(-3.5 * (t - attack) / max(duration - attack, 1e-6))
    if duration - t < release:
        value *= max(0.0, (duration - t) / release)
    return value


def render_tonal(channel: Channel, bpm: float, rate: int, seed: int) -> list[float]:
    step_seconds = 60.0 / bpm / 4.0
    total_samples = int(len(channel.tokens) * step_seconds * rate) + int(0.3 * rate)
    buffer = [0.0] * total_samples
    index = 0

    while index < len(channel.tokens):
        token = channel.tokens[index]
        if token in ("-", "R", ".", "r"):
            index += 1
            continue

        length = 1
        while index + length < len(channel.tokens) and channel.tokens[index + length] == "-":
            length += 1

        start = int(index * step_seconds * rate)
        duration = length * step_seconds
        count = min(int(duration * rate), total_samples - start)
        frequency = note_frequency(token)
        noise = Lfsr(seed + index * 7919)
        phase = 0.0

        for sample_index in range(count):
            t = sample_index / rate
            if channel.wave == "noise":
                value = noise.next()
            else:
                value = oscillator(channel.wave, phase)
                phase += frequency / rate
            buffer[start + sample_index] += value * channel.volume * envelope(t, duration)

        index += length

    return buffer


def render_drums(channel: Channel, bpm: float, rate: int, seed: int) -> list[float]:
    step_seconds = 60.0 / bpm / 4.0
    total_samples = int(len(channel.tokens) * step_seconds * rate) + int(0.3 * rate)
    buffer = [0.0] * total_samples
    noise = Lfsr(seed)

    for step, token in enumerate(channel.tokens):
        if token not in ("K", "S", "H"):
            continue

        start = int(step * step_seconds * rate)
        duration = {"K": 0.20, "S": 0.16, "H": 0.05}[token]
        count = min(int(duration * rate), total_samples - start)
        phase = 0.0
        previous = 0.0

        for sample_index in range(count):
            t = sample_index / rate
            if token == "K":
                frequency = 45.0 + 115.0 * math.exp(-t * 22.0)
                phase += frequency / rate
                value = math.sin(2.0 * math.pi * phase) * math.exp(-t * 11.0)
            elif token == "S":
                hit = noise.next()
                value = (hit * 0.8 + math.sin(2.0 * math.pi * 180.0 * t) * 0.2) * math.exp(-t * 18.0)
            else:
                hit = noise.next()
                value = (hit - previous) * 0.5 * math.exp(-t * 70.0)
                previous = hit

            buffer[start + sample_index] += value * channel.volume

    return buffer


def synthesize(song: Song, rate: int, seed: int) -> list[float]:
    tracks: list[list[float]] = []
    for channel in song.channels:
        if channel.wave == "drums":
            tracks.append(render_drums(channel, song.bpm, rate, seed))
        else:
            tracks.append(render_tonal(channel, song.bpm, rate, seed))

    length = max(len(track) for track in tracks)
    mix = [0.0] * length
    for track in tracks:
        for index, value in enumerate(track):
            mix[index] += value

    peak = max((abs(value) for value in mix), default=0.0)
    if peak > 0.95:
        scale = 0.95 / peak
        mix = [value * scale for value in mix]

    return mix


def write_wav(path: Path, samples: list[float], rate: int) -> None:
    pcm = array("h", (max(-32768, min(32767, int(value * 32767.0))) for value in samples))
    if sys.byteorder == "big":
        pcm.byteswap()

    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(pcm.tobytes())


def preview(song: Song, rate: int) -> None:
    step_seconds = 60.0 / song.bpm / 4.0
    print(f"bpm {song.bpm:g} · {song.steps} passos · {song.steps * step_seconds:.2f}s · {rate} Hz")
    for channel in song.channels:
        notes = sum(1 for token in channel.tokens if token not in ("-", "R", ".", "r"))
        print(f"  {channel.name:<8} {channel.wave:<9} volume {channel.volume:.2f} · {notes} evento(s)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chipforge",
        description="Sintetizador chiptune: partitura de texto -> WAV.",
    )
    parser.add_argument("score", help="arquivo .chip com a partitura")
    parser.add_argument("-o", "--output", help="arquivo WAV de saída (padrão: ao lado da partitura)")
    parser.add_argument(
        "--rate",
        type=int,
        default=44100,
        choices=(22050, 32000, 44100, 48000),
        help="taxa de amostragem (padrão: 44100)",
    )
    parser.add_argument("--seed", type=int, default=1, help="semente do ruído (padrão: 1)")
    parser.add_argument("--preview", action="store_true", help="mostra um resumo antes de renderizar")
    parser.add_argument("--version", action="version", version=f"chipforge {VERSION}")
    return parser


def main() -> int:
    args = build_parser().parse_args()

    try:
        text = Path(args.score).read_text(encoding="utf-8")
    except OSError as exc:
        print(f"erro: não foi possível ler {args.score}: {exc}", file=sys.stderr)
        return 2

    try:
        song = parse_score(text)
    except ScoreError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2

    if args.preview:
        preview(song, args.rate)

    output = Path(args.output) if args.output else Path(args.score).with_suffix(".wav")

    samples = synthesize(song, args.rate, args.seed)
    write_wav(output, samples, args.rate)

    duration = len(samples) / args.rate
    print(f"{output} · {duration:.2f}s · {len(samples)} amostras · {args.rate} Hz")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
