# Image de la capture d'écran de la démo de recette (scripts/recette-demo.py, préprod).
# L'image Playwright officielle, épinglée par empreinte, n'a que Python et les navigateurs : le paquet Python est
# installé par-dessus, à la version de ces navigateurs (YVE-294).
FROM mcr.microsoft.com/playwright/python:v1.65.3-noble@sha256:480ed4660a817474a498c4d4f8cd58871a6d4354e57aa048d8ed53c3f2cc17f6
RUN pip install --no-cache-dir playwright==1.65.3
