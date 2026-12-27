"""Render the soundtrack to assets/music/*.mp3.

    python tools/soundtrack/render.py                 # every track
    python tools/soundtrack/render.py reflux --wav X  # one track, also keeping its WAV in folder X

Needs numpy and scipy (the game itself doesn't: it only plays the finished files) and Windows,
whose built-in Media Foundation encoder makes the MP3s. The same code always gives the same music.
"""

import argparse
import subprocess
import sys
import tempfile
import time
import wave
import zlib
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import synth
from tracks import TRACKS

OUT = Path(__file__).resolve().parents[2] / "assets" / "music"
BITRATE = 160_000

ENCODE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Media.Transcoding.MediaTranscoder, Windows.Media, ContentType=WindowsRuntime]
$null = [Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media, ContentType=WindowsRuntime]
$ext = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$op = ($ext | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$act = ($ext | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1' })[0]
function Await($task, $type) { $t = $op.MakeGenericMethod($type).Invoke($null, @($task)); $t.Wait(); $t.Result }
$src = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:GOOP_WAV)) ([Windows.Storage.StorageFile])
$dir = Await ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync((Split-Path $env:GOOP_MP3))) ([Windows.Storage.StorageFolder])
$dst = Await ($dir.CreateFileAsync((Split-Path $env:GOOP_MP3 -Leaf), [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])
$profile = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateMp3([Windows.Media.MediaProperties.AudioEncodingQuality]::High)
$profile.Audio = [Windows.Media.MediaProperties.AudioEncodingProperties]::CreateMp3(44100, 2, [uint32]$env:GOOP_RATE)
$tc = New-Object Windows.Media.Transcoding.MediaTranscoder
$prep = Await ($tc.PrepareFileTranscodeAsync($src, $dst, $profile)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
if (-not $prep.CanTranscode) { throw "cannot encode: $($prep.FailureReason)" }
$act.MakeGenericMethod([double]).Invoke($null, @($prep.TranscodeAsync())).Wait()
"""


def write_wav(path: Path, x: np.ndarray) -> None:
    dither = np.random.default_rng(1).uniform(-0.5, 0.5, x.shape)
    data = np.clip(np.round(x * 32767 + dither), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(synth.SR)
        f.writeframes(data.tobytes())


def trim(x: np.ndarray) -> np.ndarray:
    """Cut the silence after the last echo, with a short fade so the end is clean."""
    loud = np.flatnonzero(np.abs(x).max(1) > 10 ** (-56 / 20))
    x = x[: loud[-1] + synth.SR // 2].copy()
    fade = min(len(x), 2 * synth.SR)
    x[-fade:] *= np.linspace(1, 0, fade)[:, None] ** 1.5
    return x


def encode(wav: Path, mp3: Path) -> None:
    import os

    env = dict(os.environ, GOOP_WAV=str(wav.resolve()), GOOP_MP3=str(mp3.resolve()), GOOP_RATE=str(BITRATE))
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ENCODE], env=env, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tracks", nargs="*", metavar="track", help=", ".join(TRACKS))
    ap.add_argument("--wav", type=Path, help="keep the WAVs in this folder")
    ap.add_argument("--no-mp3", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.wav or Path(tmp)
        folder.mkdir(parents=True, exist_ok=True)
        for name in args.tracks or TRACKS:
            t0 = time.time()
            synth.rng.bit_generator.state = np.random.default_rng(
                zlib.crc32(name.encode())
            ).bit_generator.state
            x = trim(TRACKS[name]().mix(report=True))
            write_wav(folder / f"{name}.wav", x)
            if not args.no_mp3:
                encode(folder / f"{name}.wav", OUT / f"{name}.mp3")
            print(
                f"{name}: {len(x) / synth.SR:.0f} s, {synth.loudness(x):.1f} LUFS, peak {np.abs(x).max():.2f}, {time.time() - t0:.0f} s to render",
                flush=True,
            )


if __name__ == "__main__":
    main()
