"""Official Taobao affiliate search; no credentials or product exports in git."""
import argparse
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse
from decimal import Decimal, InvalidOperation
import httpx

METHOD = "taobao.tbk.dg.material.optional.upgrade"
ENDPOINT = "https://eco.taobao.com/router/rest"

def sign(params, secret):
    message = "".join(k + str(params[k]) for k in sorted(params) if k != "sign")
    return hmac.new(secret.encode(), message.encode(), hashlib.md5).hexdigest().upper()

def credentials():
    names = ("TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID")
    values = [os.getenv(n, "").strip() for n in names]
    if not all(values):
        raise ValueError("Missing: " + ", ".join(n for n,v in zip(names,values) if not v))
    if not values[2].isdigit():
        raise ValueError("TAOBAO_ADZONE_ID must be numeric")
    return values

def https_url(value):
    if not isinstance(value, str):
        return None
    if value.startswith("//"):
        value = "https:" + value
    p = urlparse(value)
    return value if p.scheme == "https" and p.hostname else None

def normalize(row):
    b = row.get("item_basic_info") or {}
    p = row.get("price_promotion_info") or {}
    pub = row.get("publish_info") or {}
    item = row.get("item_id")
    if not item or not b.get("title"):
        return None
    try:
        price = Decimal(str(p.get("zk_final_price")))
        price = str(price) if price.is_finite() and price > 0 else None
    except InvalidOperation:
        price = None
    return dict(product_id="taobao:"+str(item), title_cn=b["title"],
        category_id=str(b.get("category_id") or ""), product_url=https_url(pub.get("click_url")),
        image_url=https_url(b.get("pict_url")), price_cny=price, source="TAOBAO_OFFICIAL",
        sales_volume=b.get("volume"), shop_title=b.get("shop_title"),
        sku_verified=False, scores={}, verification_status="API_LISTING_ONLY")

def search(keyword, page=1, page_size=20, client=None):
    key, secret, adzone = credentials()
    params = dict(method=METHOD, app_key=key, sign_method="hmac",
        timestamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
        v="2.0", format="json", adzone_id=adzone, q=keyword,
        page_no=str(page), page_size=str(page_size))
    params["sign"] = sign(params, secret)
    def request(c):
        try:
            response = c.post(ENDPOINT, data=params)
            response.raise_for_status()
        except httpx.HTTPError:
            raise RuntimeError("Taobao HTTP request failed") from None
        data = response.json()
        if "error_response" in data:
            e = data["error_response"]
            raise RuntimeError("Taobao API error code="+str(e.get("code"))+
                " sub_code="+str(e.get("sub_code")))
        result = data.get("tbk_dg_material_optional_upgrade_response")
        if not isinstance(result, dict):
            raise RuntimeError("Unexpected Taobao response schema")
        rows = (result.get("result_list") or {}).get("map_data", [])
        if not isinstance(rows, list):
            raise RuntimeError("Unexpected Taobao item list")
        return [x for row in rows if (x := normalize(row)) is not None]
    if client is not None:
        return request(client)
    with httpx.Client(timeout=30, follow_redirects=False) as c:
        return request(c)

def collect_taobao():
    keywords = json.loads(os.getenv("TAOBAO_KEYWORDS_JSON", "[]"))
    if not isinstance(keywords,list) or any(not isinstance(k,str) or not k.strip() for k in keywords):
        raise ValueError("TAOBAO_KEYWORDS_JSON must be an array of keywords")
    if not keywords:
        return
    if os.getenv("TAOBAO_DATA_USE_APPROVED") != "1":
        raise ValueError("Confirm data retention/use permissions before collecting")
    pages = int(os.getenv("TAOBAO_PAGES", "1"))
    if not 1 <= pages <= 5:
        raise ValueError("TAOBAO_PAGES must be 1-5")
    seen = set()
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        for keyword in keywords:
            for page in range(1,pages+1):
                items = search(keyword,page,client=client)
                if not items:
                    break
                for item in items:
                    if item["product_id"] not in seen:
                        seen.add(item["product_id"])
                        yield item
                time.sleep(1)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("keyword")
    args = parser.parse_args()
    items = search(args.keyword)
    print(json.dumps({"count":len(items),"with_price":sum(x["price_cny"] is not None for x in items)},ensure_ascii=False))
