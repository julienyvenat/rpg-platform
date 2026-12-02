# Banc GTX 1080 (Pascal, sm_61). Les roues PyTorch cu126 couvrent encore Pascal,
# contrairement aux roues cu128 et plus récentes : ne pas monter de version sans vérifier.
FROM nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/cache/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-pip python3-venv sox libsox-fmt-all libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt constraints.txt /bench/
# Deux couches : torch (~1,5 Go) reste en cache si l'installation suivante échoue.
RUN pip3 install --index-url https://download.pytorch.org/whl/cu126 torch==2.7.1 torchaudio==2.7.1
# Roues uniquement : aucune compilation de paquet source dans l'image.
RUN pip3 install --only-binary=:all: -c /bench/constraints.txt -r /bench/requirements.txt

COPY gpubench /bench/gpubench
WORKDIR /bench
ENTRYPOINT ["python3", "-m", "gpubench.run", "--out", "/resultats"]
