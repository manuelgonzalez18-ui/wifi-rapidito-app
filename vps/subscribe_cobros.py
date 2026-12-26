"""Run only on the bot with the billing handler installed and verified."""
import argparse
import os
import re
import hashlib
import hmac
from pathlib import Path
import httpx
if __package__:
    from .rapidito_cobros import WABA, PHONE
else:
    from rapidito_cobros import WABA, PHONE


def run(client, original, activate=False):
    def read(path, **params):
        return client.get(path, params=params).raise_for_status().json()

    def apps(account):
        data = read(account+"/subscribed_apps")
        if data.get("paging",{}).get("next"):
            raise RuntimeError("Multiple pages, inspect manually")
        return {a["whatsapp_business_api_data"]["id"] for a in data["data"]}

    target = read(WABA+"/phone_numbers",fields="id,display_phone_number")
    numbers = target["data"]
    if (len(numbers)!=1 or target.get("paging",{}).get("next") or numbers[0]["id"]!=PHONE
            or re.sub("[^0-9]","",numbers[0]["display_phone_number"])!="584242189621"):
        raise RuntimeError("Unexpected billing account")
    source, before = apps(original), apps(WABA)
    if len(source)!=1 or not before or before==source:
        raise RuntimeError("Check existing subscriptions")
    if source <= before:
        return "Already subscribed"
    if not activate:
        return "Ready for additional subscription"
    if len(before)!=1:
        raise RuntimeError("Review additional apps before subscribing")
    # An additive subscription. Never delete or replace the CRM callback.
    result = client.post(WABA+"/subscribed_apps").raise_for_status().json()
    if result.get("success") is not True or apps(WABA)!=before|source:
        raise RuntimeError("Reconcile subscriptions manually before retrying")
    return "Verified both subscriptions"


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--activate",action="store_true")
    args=parser.parse_args()
    token=os.environ["META_ACCESS_TOKEN"]
    version=os.getenv("META_GRAPH_VERSION","v23.0")
    if not re.fullmatch(r"v[0-9]+[.][0-9]+",version):
        raise ValueError("Invalid graph version")
    if args.activate:
        import shutil
        for cmd in ("tesseract","pdftotext","prlimit","setpriv"):
            if not shutil.which(cmd):
                raise RuntimeError("Missing "+cmd)
        secret=Path("/var/lib/rapidito-cobros/app-secret").read_bytes().strip()
        if not re.fullmatch(b"[0-9a-fA-F]{32}",secret):
            raise ValueError("Invalid app secret")
        # An intentionally empty event must be accepted only with a valid signature.
        data=b'{"object":"whatsapp_business_account","entry":[]}'
        sig="sha256="+hmac.new(secret,data,"sha256").hexdigest()
        for signature,expected in [("sha256="+"0"*64,403),(sig,200)]:
            response=httpx.post("https://webhook.wifirapidito.com/webhook",content=data,
                headers={"Content-Type":"application/json","X-Hub-Signature-256":signature},timeout=12)
            if response.status_code!=expected or response.headers.get("x-rapidito-routing")!="billing-v1":
                raise RuntimeError("Public handler not verified")
    with httpx.Client(base_url="https://graph.facebook.com/"+version+"/",
                      headers={"Authorization":"Bearer "+token},timeout=12) as client:
        print(run(client,os.environ["META_WABA_ID"],args.activate))
