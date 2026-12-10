#!/bin/bash
cd "$(dirname "$0")"

pip3 install -r requirements.txt || pip3 install --break-system-packages -r requirements.txt

python3 manage.py migrate
python3 manage.py runserver
