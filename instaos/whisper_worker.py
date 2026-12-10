# -*- coding: utf-8 -*-
"""Transcreve um vídeo com faster-whisper na GPU e grava os trechos em JSON.

Roda no env `vtrans_clean` (no `openvoice_gpu2`, onde o Lumio roda, a DLL do torch
está quebrada). Chamado por transcricao_local.py:

    python whisper_worker.py VIDEO.mp4 SAIDA.json [modelo]
"""
import json
import sys


def main():
    video, saida = sys.argv[1], sys.argv[2]
    modelo = sys.argv[3] if len(sys.argv) > 3 else "large-v3"
    from faster_whisper import WhisperModel
    try:
        m = WhisperModel(modelo, device="cuda", compute_type="float16")
    except Exception:
        m = WhisperModel(modelo, device="cpu", compute_type="int8")
    segs, info = m.transcribe(video, language="pt", vad_filter=True, beam_size=5)
    trechos = [{"ini": round(s.start, 2), "fim": round(s.end, 2), "texto": s.text.strip()}
               for s in segs if s.text.strip()]
    with open(saida, "w", encoding="utf-8") as f:
        json.dump({"duracao": round(info.duration, 2), "trechos": trechos}, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
