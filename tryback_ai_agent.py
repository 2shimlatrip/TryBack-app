import os
import json
import datetime
import requests
from fpdf import FPDF

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
STRIPE_KEY = os.environ["STRIPE_SECRET_KEY"]
FIREBASE_URL = os.environ["FIREBASE_DB_URL"].rstrip("/")


def call_gemini(prompt):
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_KEY,
    }
    # Step 1: API key ke liye available models ki list lein
    models_res = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers=headers,
        timeout=30,
    )
    print("MODELS STATUS:", models_res.status_code)
    print("MODELS BODY:", models_res.text[:1000])
    models_res.raise_for_status()

    # Step 2: generateContent support karne wala flash model (ya koi bhi valid model) chunein
    models = models_res.json().get("models", [])
    valid = [
        m["name"]
        for m in models
        if "generateContent" in m.get("supportedGenerationMethods", [])
    ]
    chosen = next(
        (
            n
            for n in valid
            if "flash" in n
            and "tts" not in n
            and "image" not in n
            and "audio" not in n
        ),
        next(
            (n for n in valid if "tts" not in n and "image" not in n and "audio" not in n),
            valid[0],
        ),
    )
    print("USING MODEL:", chosen)

    # Step 3: API call karein (chosen mein 'models/...' pehle se hota hai)
    url = f"https://generativelanguage.googleapis.com/v1beta/{chosen}:generateContent"
    res = requests.post(
        url,
        headers=headers,
        json={"contents": [{"parts": [{"text": prompt}]}]},
        timeout=90,
    )
    print("GEMINI STATUS:", res.status_code)
    print("GEMINI RESPONSE:", res.text[:500])
    res.raise_for_status()
    text = res.json()["candidates"][0]["content"]["parts"][0]["text"]
    return text.strip()


def create_product_plan():
    prompt = """Choose 1 trending US digital PDF guide topic (productivity, budget, wellness, or AI prompts).
Return ONLY valid JSON with no extra text:
{"id": "unique-slug-id", "title": "Product Title", "subtitle": "Short subtitle", "description": "2 sentence sales description", "price_usd": 17}"""
    raw = call_gemini(prompt).replace("```json", "").replace("```", "").strip()
    return json.loads(raw)


def generate_pdf(meta, filename):
  pdf = FPDF()
  pdf.set_auto_page_break(auto=True, margin=15)

  # Cover page
  pdf.add_page()
  pdf.set_font("Arial", "B", 24)
  pdf.multi_cell(0, 15, meta["title"], align="C")
  pdf.ln(5)
  pdf.set_font("Arial", "", 14)
  pdf.multi_cell(0, 10, meta["subtitle"], align="C")

  # 28 content pages
  for idx, ch in enumerate(meta["chapters"][:28], start=1):
    pdf.add_page()
    pdf.set_font("Arial", "B", 16)
    ch_clean = ch.encode("latin-1", "replace").decode("latin-1")
    pdf.multi_cell(0, 10, f"Page {idx}: {ch_clean}")
    pdf.ln(3)
    content = call_gemini(
        f"Write practical, clear US-audience content (250 words) for page {idx}:"
        f" '{ch}' of the guide '{meta['title']}'. Plain text only, no markdown."
    )
    pdf.set_font("Arial", "", 11)
    clean_text = content.encode("latin-1", "replace").decode("latin-1")
    pdf.multi_cell(0, 7, clean_text)

  pdf.output(filename)


def create_stripe_listing(meta, pdf_url):
  headers = {"Authorization": f"Bearer {STRIPE_KEY}"}

  # 1. Create Product
  p = requests.post(
      "https://api.stripe.com/v1/products",
      headers=headers,
      data={"name": meta["title"], "description": meta["description"]},
  ).json()

  # 2. Create Price (USD)
  price = requests.post(
      "https://api.stripe.com/v1/prices",
      headers=headers,
      data={
          "unit_amount": int(meta["price_usd"] * 100),
          "currency": "usd",
          "product": p["id"],
      },
  ).json()

  # 3. Create Payment Link with automatic PDF redirect after payment
  link = requests.post(
      "https://api.stripe.com/v1/payment_links",
      headers=headers,
      data={
          "line_items[0][price]": price["id"],
          "line_items[0][quantity]": 1,
          "after_completion[type]": "redirect",
          "after_completion[redirect][url]": pdf_url,
      },
  ).json()

  return link.get("url", ""), p.get("id", "")


def fetch_stripe_sales():
  headers = {"Authorization": f"Bearer {STRIPE_KEY}"}
  bal = requests.get("https://api.stripe.com/v1/balance", headers=headers).json()
  avail = bal.get("available", [{}])[0]
  pending = bal.get("pending", [{}])[0]
  return {
      "availableAmount": avail.get("amount", 0) / 100,
      "pendingAmount": pending.get("amount", 0) / 100,
      "currency": avail.get("currency", "usd").upper(),
      "updatedAt": datetime.datetime.utcnow().isoformat(),
  }


def main():
  meta = create_product_plan()
  os.makedirs("generated_pdfs", exist_ok=True)
  pdf_path = f"generated_pdfs/{meta['id']}.pdf"
  pdf_url = f"https://2shimlatrip.github.io/TryBack-app/{pdf_path}"

  generate_pdf(meta, pdf_path)

  checkout_url, stripe_product_id = create_stripe_listing(meta, pdf_url)
  sales_data = fetch_stripe_sales()

  product_payload = {
      "title": meta["title"],
      "subtitle": meta["subtitle"],
      "description": meta["description"],
      "priceUSD": meta["price_usd"],
      "pages": 28,
      "checkoutUrl": checkout_url,
      "stripeProductId": stripe_product_id,
      "pdfPath": pdf_url,
      "active": True,
      "createdAt": datetime.datetime.utcnow().isoformat(),
  }
  requests.put(
      f"{FIREBASE_URL}/products/{meta['id']}.json", json=product_payload
  )
  requests.put(f"{FIREBASE_URL}/sales_summary.json", json=sales_data)
  print("Success:", meta["title"], "| Payment Link:", checkout_url)


if __name__ == "__main__":
  main()
