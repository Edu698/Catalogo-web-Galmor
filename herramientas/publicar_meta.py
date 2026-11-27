"""Publica fotos en la página de Facebook y el Instagram de Galmor Textiles (API de Meta).

Solo habla con graph.facebook.com. El token del usuario del sistema no está en este archivo:
el proxy de la sesión lo agrega a cada pedido. El token de la página se pide al vuelo y nunca se muestra.

Uso:
  python3 publicar_meta.py probar
  python3 publicar_meta.py publicar TEXTO.txt FOTO1.jpg [FOTO2.jpg ...] [--solo-facebook | --solo-instagram]
  python3 publicar_meta.py editar-facebook ID_DEL_POST TEXTO.txt
  python3 publicar_meta.py reel TEXTO.txt VIDEO.mp4 [--solo-facebook | --solo-instagram]
  Con --solo-facebook se puede añadir --programar=AAAA-MM-DDTHH:MM (hora de Perú).

Los videos se suben a rupload.facebook.com (Reels de Facebook e Instagram).
"""
import datetime
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API = "https://graph.facebook.com/v21.0"


def pedir(metodo, ruta, datos=None, archivo=None, token=None):
    url = f"{API}/{ruta.lstrip('/')}"
    datos = dict(datos or {})
    if token:
        datos["access_token"] = token
    if metodo == "GET":
        if datos:
            url += "?" + urllib.parse.urlencode(datos)
        req = urllib.request.Request(url)
    elif archivo:
        # Reason: subir una foto exige multipart/form-data; se arma a mano para no instalar nada.
        limite = uuid.uuid4().hex
        partes = []
        for k, v in datos.items():
            partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        with open(archivo, "rb") as f:
            contenido = f.read()
        partes.append(f'--{limite}\r\nContent-Disposition: form-data; name="source"; filename="foto.jpg"\r\n'
                      f"Content-Type: image/jpeg\r\n\r\n".encode() + contenido + b"\r\n")
        partes.append(f"--{limite}--\r\n".encode())
        req = urllib.request.Request(url, data=b"".join(partes), method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={limite}"})
    else:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(datos).encode(), method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        error = json.load(e).get("error", {})
        sys.exit(f"Error de Meta en {ruta}: {error.get('message')} (código {error.get('code')})")


def pagina_galmor():
    paginas = pedir("GET", "me/accounts", {"fields": "id,name,access_token,instagram_business_account{id,username}"})
    if not paginas.get("data"):
        sys.exit("El token no ve ninguna página. Revisa los activos asignados al usuario del sistema.")
    return paginas["data"][0]


def probar():
    yo = pedir("GET", "me", {"fields": "id,name"})
    p = pagina_galmor()
    ig = p.get("instagram_business_account") or {}
    print(f"Token de: {yo['name']}")
    print(f"Página: {p['name']} (id {p['id']})")
    print(f"Instagram: @{ig.get('username', '— no conectado —')}")


def programar_datos(datos, programar):
    # Facebook guarda y publica el post a la hora indicada (UNIX, entre 10 min y 29 días a futuro).
    if programar:
        datos.update({"published": "false", "scheduled_publish_time": str(programar)})
    return datos


def publicar(texto, fotos, facebook=True, instagram=True, programar=None):
    p = pagina_galmor()
    token_pagina = p["access_token"]
    # Fotos subidas a la página sin publicar: sirven al post de Facebook y dan la URL pública para Instagram.
    ids = [pedir("POST", f"{p['id']}/photos", {"published": "false"}, archivo=f, token=token_pagina)["id"] for f in fotos]

    if facebook:
        datos = {"message": texto}
        for i, foto in enumerate(ids):
            datos[f"attached_media[{i}]"] = json.dumps({"media_fbid": foto})
        post = pedir("POST", f"{p['id']}/feed", programar_datos(datos, programar), token=token_pagina)
        print(f"Facebook{' programado' if programar else ''}: https://www.facebook.com/{post['id']}")

    if instagram:
        ig = (p.get("instagram_business_account") or {}).get("id")
        if not ig:
            sys.exit("La página no tiene Instagram conectado.")
        urls = [pedir("GET", foto, {"fields": "images"}, token=token_pagina)["images"][0]["source"] for foto in ids]
        if len(urls) == 1:
            contenedor = pedir("POST", f"{ig}/media", {"image_url": urls[0], "caption": texto})["id"]
        else:
            hijos = [pedir("POST", f"{ig}/media", {"image_url": u, "is_carousel_item": "true"})["id"] for u in urls]
            contenedor = pedir("POST", f"{ig}/media",
                               {"media_type": "CAROUSEL", "children": ",".join(hijos), "caption": texto})["id"]
        for _ in range(30):  # Instagram procesa las fotos antes de dejar publicar
            if pedir("GET", contenedor, {"fields": "status_code"}).get("status_code") == "FINISHED":
                break
            time.sleep(4)
        media = pedir("POST", f"{ig}/media_publish", {"creation_id": contenedor})["id"]
        print(f"Instagram: {pedir('GET', media, {'fields': 'permalink'})['permalink']}")


def subir_video(url, archivo, token):
    # Reason: los videos van en bruto a rupload.facebook.com con el token en la cabecera, no en multipart.
    with open(archivo, "rb") as f:
        contenido = f.read()
    req = urllib.request.Request(url, data=contenido, method="POST", headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(contenido))})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Error de Meta al subir el video: {e.read().decode()[:300]}")


def esperar(objeto, campo, listo, token=None):
    for _ in range(60):  # Meta procesa el video antes de dejar publicarlo
        estado = pedir("GET", objeto, {"fields": campo}, token=token).get(campo)
        if listo(estado):
            return estado
        time.sleep(5)
    sys.exit(f"Meta no terminó de procesar {objeto}: {estado}")


def publicar_reel(texto, video, facebook=True, instagram=True, programar=None):
    p = pagina_galmor()
    token_pagina = p["access_token"]
    if facebook:
        inicio = pedir("POST", f"{p['id']}/video_reels", {"upload_phase": "start"}, token=token_pagina)
        subir_video(inicio["upload_url"], video, token_pagina)
        datos = {"upload_phase": "finish", "video_id": inicio["video_id"], "description": texto,
                 "video_state": "SCHEDULED" if programar else "PUBLISHED"}
        if programar:
            datos["scheduled_publish_time"] = str(programar)
        pedir("POST", f"{p['id']}/video_reels", datos, token=token_pagina)
        print(f"Facebook Reel{' programado' if programar else ''}: https://www.facebook.com/reel/{inicio['video_id']}")
    if instagram:
        ig = (p.get("instagram_business_account") or {}).get("id")
        if not ig:
            sys.exit("La página no tiene Instagram conectado.")
        cont = pedir("POST", f"{ig}/media", {"media_type": "REELS", "upload_type": "resumable",
                                              "caption": texto, "share_to_feed": "true"}, token=token_pagina)
        subir_video(cont["uri"], video, token_pagina)
        esperar(cont["id"], "status_code", lambda s: s == "FINISHED" or s == "ERROR", token=token_pagina)
        media = pedir("POST", f"{ig}/media_publish", {"creation_id": cont["id"]}, token=token_pagina)["id"]
        print(f"Instagram Reel: {pedir('GET', media, {'fields': 'permalink'}, token=token_pagina)['permalink']}")


def publicar_historia(foto, facebook=True, instagram=True):
    # Historia con una foto 9:16. La API no permite stickers de enlace: el link va escrito en la imagen o en el perfil.
    p = pagina_galmor()
    token_pagina = p["access_token"]
    foto_id = pedir("POST", f"{p['id']}/photos", {"published": "false"}, archivo=foto, token=token_pagina)["id"]
    if facebook:
        r = pedir("POST", f"{p['id']}/photo_stories", {"photo_id": foto_id}, token=token_pagina)
        print(f"Facebook historia: {r.get('post_id', r)}")
    if instagram:
        ig = (p.get("instagram_business_account") or {}).get("id")
        url = pedir("GET", foto_id, {"fields": "images"}, token=token_pagina)["images"][0]["source"]
        cont = pedir("POST", f"{ig}/media", {"media_type": "STORIES", "image_url": url}, token=token_pagina)["id"]
        esperar(cont, "status_code", lambda s: s == "FINISHED" or s == "ERROR", token=token_pagina)
        media = pedir("POST", f"{ig}/media_publish", {"creation_id": cont}, token=token_pagina)["id"]
        print(f"Instagram historia: {media}")


def hora_programada(args):
    # --programar=AAAA-MM-DDTHH:MM en hora de Perú (UTC-5). Solo Facebook: la API de Instagram no programa.
    valor = next((a.split("=", 1)[1] for a in args if a.startswith("--programar=")), None)
    if not valor:
        return None
    if "--solo-facebook" not in args:
        sys.exit("Para programar usa también --solo-facebook (Instagram no permite programar por API).")
    lima = datetime.timezone(datetime.timedelta(hours=-5))
    return int(datetime.datetime.strptime(valor, "%Y-%m-%dT%H:%M").replace(tzinfo=lima).timestamp())


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["probar"]:
        probar()
    elif args[:1] == ["comentar-facebook"] and len(args) == 3:
        with open(args[2], encoding="utf-8") as f:
            c = pedir("POST", f"{args[1]}/comments", {"message": f.read().strip()},
                      token=pagina_galmor()["access_token"])
        print(f"Comentario publicado: {c['id']}")
    elif args[:1] == ["historia"] and len(args) >= 2:
        opciones = {a for a in args if a.startswith("--")}
        publicar_historia(args[1], facebook="--solo-instagram" not in opciones, instagram="--solo-facebook" not in opciones)
    elif args[:1] == ["reprogramar-facebook"] and len(args) == 3:
        # Cambia la hora de un post o reel ya programado (ID del post o del video).
        hora = hora_programada([f"--programar={args[2]}", "--solo-facebook"])
        pedir("POST", args[1], {"scheduled_publish_time": str(hora)}, token=pagina_galmor()["access_token"])
        print(f"Facebook reprogramado {args[1]} para {args[2]} (hora de Perú)")
    elif args[:1] == ["reel"] and len(args) >= 3:
        opciones = {a for a in args if a.startswith("--")}
        with open(args[1], encoding="utf-8") as f:
            pie = f.read().strip()
        publicar_reel(pie, args[2], facebook="--solo-instagram" not in opciones,
                      instagram="--solo-facebook" not in opciones, programar=hora_programada(args))
    elif args[:1] == ["editar-facebook"] and len(args) == 3:
        # Instagram no deja cambiar el texto por API; Facebook sí.
        with open(args[2], encoding="utf-8") as f:
            pedir("POST", args[1], {"message": f.read().strip()}, token=pagina_galmor()["access_token"])
        print(f"Facebook editado: https://www.facebook.com/{args[1]}")
    elif args[:1] == ["publicar"] and len(args) >= 3:
        opciones = {a for a in args if a.startswith("--")}
        archivos = [a for a in args[1:] if not a.startswith("--")]
        with open(archivos[0], encoding="utf-8") as f:
            pie = f.read().strip()
        publicar(pie, archivos[1:], facebook="--solo-instagram" not in opciones,
                 instagram="--solo-facebook" not in opciones, programar=hora_programada(args))
    else:
        sys.exit(__doc__)
