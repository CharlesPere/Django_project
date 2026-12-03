
# -*- coding: utf-8 -*-

import os
import time
import django
import base64
import requests

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "my_django.settings")
django.setup()

from django.conf import settings

URL = "https://helbplays2627.alwaysdata.net/chat.php"

message = "my name is hola !"

while True:
    try:
        message64 = base64.b64encode(
            message.encode("utf-8")
        ).decode("ascii")

        params = {
            "uid": "18",
            "key": "AbAp39YYGnxEfY3Qs7IK8mRXH",
            "message": message64
        }

        response = requests.get(
            URL,
            params=params,
            timeout=10
        )

        print("Message sent:", response.status_code)

    except requests.RequestException as e:
        print("Error:", str(e))

    time.sleep(30)
