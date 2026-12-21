# Banc d'identité v1.2, image Fish Speech (GTX 1080, Pascal sm_61). torch 2.7.1 cu126 comme les autres bancs (les roues
# cu128 et plus récentes n'ont plus Pascal) ; Fish Speech installé sans ses dépendances, celles de l'inférence étant
# listées à la main dans requirements-fish.txt (ni interface web, ni entraînement, ni pyaudio qui se compile).
FROM nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/cache/huggingface \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv git libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv

RUN pip install --index-url https://download.pytorch.org/whl/cu126 torch==2.7.1 torchaudio==2.7.1
COPY requirements-fish.txt constraints-fish.txt /bench/
# Trois dépendances pur Python publiées seulement en source (hydra-core, descript-audio-codec, descript-audiotools) :
# installées avant, le reste en roues uniquement.
RUN pip install antlr4-python3-runtime==4.9.3 argbind==0.3.9 randomname==0.2.1
RUN pip install --only-binary=:all: -c /bench/constraints-fish.txt -r /bench/requirements-fish.txt

# Code de Fish Speech figé (ident_config.FISH["code_commit"]).
ARG FISH_COMMIT=d3df50503b36314a964f66cac1af1e19e95bcfa3
RUN git clone -q https://github.com/fishaudio/fish-speech /opt/fish-speech \
    && git -C /opt/fish-speech checkout -q $FISH_COMMIT \
    && pip install --no-deps -e /opt/fish-speech

COPY gpubench /bench/gpubench
WORKDIR /bench
ENTRYPOINT ["python", "-m", "gpubench.ident_run", "--out", "/resultats"]
