# ChipForge

Sintetizador chiptune em Python puro. Uma partitura de texto vira um WAV mono
de 16 bits — sem bibliotecas externas, sem samples.

## Recursos

- Canais ilimitados, cada um com onda e volume próprios.
- Ondas: `square`, `triangle`, `saw`, `noise` e `drums`.
- Notas com sustenido/bemol (`C#4`, `Bb3`) e oitavas de -1 a 9.
- `-` prolonga a nota anterior; `R` é pausa.
- Bateria sintetizada: `K` (kick), `S` (snare), `H` (hat).
- Ruído determinístico via LFSR — a mesma seed gera o mesmo WAV.
- Mixagem com normalização e proteção de clipping.
- Saída WAV 22.050 / 32.000 / 44.100 / 48.000 Hz.

## Uso

```bash
python chipforge.py examples/neon_run.chip
python chipforge.py examples/neon_run.chip -o neon.wav --preview
python chipforge.py musica.chip --rate 48000 --seed 42
```

| Opção | Descrição |
| --- | --- |
| `score` | arquivo `.chip` |
| `-o`, `--output` | WAV de saída (padrão: mesmo nome da partitura) |
| `--rate` | 22050, 32000, 44100 ou 48000 Hz |
| `--seed` | semente do ruído (padrão 1) |
| `--preview` | resumo dos canais antes de renderizar |

## Formato da partitura

```text
; comentário
bpm 132

channel lead  square   0.22
channel bass  triangle 0.30
channel drums drums    0.20

---
lead  E5 - G5 - B5 - A5 - G5 - E5 - D5 - E5 -
bass  E2 - E2 - C2 - C2 - D2 - D2 - B1 - B1 -
drums K - H - S - H - K - K - S - H -
```

- Antes de `---`: `bpm` e declarações `channel <nome> <onda> <volume>`.
- Depois de `---`: `<nome> <passo> <passo> ...`.
- Todos os canais precisam ter a mesma quantidade de passos.
- Cada passo equivale a uma semicolcheia (`60 / bpm / 4` segundos).

## Como funciona

Cada nota vira uma soma de amostras: a fase avança `freq / taxa` por amostra e
a onda é calculada por fórmula. O envelope tem ataque curto, decaimento
exponencial e fade de saída para evitar clique.

A bateria não usa samples: kick é uma senoide com varredura de frequência,
snare mistura ruído com um tom de 180 Hz e o hat é ruído diferenciado
(passa-alta simples). O ruído vem de um LFSR de 15 bits, então o resultado é
reproduzível.

No fim, todas as faixas são somadas, normalizadas se o pico passar de 0,95 e
convertidas para PCM 16 bits.

## Estrutura

```
chipforge/
├── chipforge.py
├── examples/neon_run.chip
└── README.md
```

## Licença

MIT.
