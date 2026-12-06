#!/bin/bash
# Lance HELB Incognito : installe les dépendances, crée la base de données puis démarre le serveur.
cd "$(dirname "$0")"

# Django est déjà installé ; on ajoute les paquets utilisés par le projet
pip3 install -r requirements.txt || pip3 install --break-system-packages -r requirements.txt

python3 manage.py migrate
python3 manage.py runserver
