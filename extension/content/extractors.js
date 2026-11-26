(() => {
  "use strict";

  const SEARCH_URL_RE = /(?:[?&]q=|\/ara\?|\/sr\?|\/search\?|\/s\?(?:[^#]*&)?k=)/i;

  function cleanText(value) {
    if (typeof value !== "string") return null;
    const trimmed = value.replace(/\s+/g, " ").trim();
    return trimmed.length > 0 ? trimmed : null;
  }

  function queryText(selectors, root = document) {
    for (const sel of selectors) {
      const el = root.querySelector(sel);
      if (el) {
        const txt = cleanText(el.textContent || "");
        if (txt) return txt;
      }
    }
    return null;
  }

  function queryAttr(selectors, attr, root = document) {
    for (const sel of selectors) {
      const el = root.querySelector(sel);
      if (el) {
        const val = cleanText(el.getAttribute(attr) || "");
        if (val) return val;
      }
    }
    return null;
  }

  function parsePrice(raw, isJsonLd = false) {
    if (typeof raw === "number") {
      return Number.isFinite(raw) && raw > 0 ? Math.round(raw * 100) / 100 : null;
    }
    if (typeof raw !== "string") return null;
    if (/[$€£]|\b(?:USD|EUR|GBP)\b/i.test(raw) && !/(?:TRY|TL|₺)/i.test(raw)) {
      return null;
    }
    const stripped = raw
      .replace(/TRY|TL|₺|\u00a0/gi, " ")
      .replace(/\s+/g, " ")
      .trim();
    const match = stripped.match(/(\d[\d.,]*)/);
    if (!match) return null;

    let token = match[1].replace(/[.,]+$/, "");
    if (!token) return null;

    const hasDot = token.includes(".");
    const hasComma = token.includes(",");

    if (hasDot && hasComma) {
      if (token.lastIndexOf(",") > token.lastIndexOf(".")) {
        token = token.replace(/\./g, "").replace(",", ".");
      } else {
        token = token.replace(/,/g, "");
      }
    } else if (hasComma) {
      const parts = token.split(",");
      if (parts.length === 2 && parts[1].length <= 2) {
        token = parts[0] + "." + parts[1];
      } else {
        token = token.replace(/,/g, "");
      }
    } else if (hasDot) {
      const dotCount = (token.match(/\./g) || []).length;
      if (dotCount > 1) {
        token = token.replace(/\./g, "");
      } else {
        const parts = token.split(".");
        // TRY prices never use 3 decimal places; X.XXX is always thousands separator.
        if (parts[1].length === 3) {
          token = parts[0] + parts[1];
        } else if (!isJsonLd && parts[1].length > 2) {
          token = parts[0] + parts[1];
        }
      }
    }

    const num = Number(token);
    if (!Number.isFinite(num) || num <= 0) return null;
    return Math.round(num * 100) / 100;
  }

  function parseScore(raw) {
    if (typeof raw === "number") {
      return Number.isFinite(raw) && raw >= 0 && raw <= 10 ? Math.round(raw * 100) / 100 : null;
    }
    if (typeof raw !== "string") return null;
    const pct = raw.match(/%\s*(\d{1,3}(?:[.,]\d{1,2})?)|(\d{1,3}(?:[.,]\d{1,2})?)\s*%/);
    if (pct) {
      const pVal = Number((pct[1] || pct[2]).replace(",", "."));
      if (Number.isFinite(pVal) && pVal >= 0 && pVal <= 100) {
        return Math.round((pVal / 10) * 100) / 100;
      }
      return null;
    }
    const outOfFive = raw.match(/(\d(?:[.,]\d{1,2})?)\s*\/\s*5\b/);
    if (outOfFive) {
      const fVal = Number(outOfFive[1].replace(",", "."));
      if (Number.isFinite(fVal) && fVal >= 0 && fVal <= 5) {
        return Math.round(fVal * 2 * 100) / 100;
      }
      return null;
    }
    const m = raw.match(/(\d{1,2}(?:[.,]\d{1,2})?)/);
    if (!m) return null;
    const val = Number(m[1].replace(",", "."));
    if (!Number.isFinite(val) || val < 0 || val > 10) return null;
    return Math.round(val * 100) / 100;
  }

  function parseShipping(raw) {
    if (raw === 0) return 0;
    const text = cleanText(raw);
    if (!text) return null;
    if (/ücretsiz|bedava|kargo\s*dahil|free\s*shipping/i.test(text)) {
      return 0;
    }
    const price = parsePrice(text);
    return price !== null ? price : null;
  }

  function resolveUrl(candidate) {
    const cleaned = cleanText(candidate);
    if (!cleaned) return null;
    try {
      const resolved = new URL(cleaned, window.location.href);
      if (resolved.protocol === "http:" || resolved.protocol === "https:") {
        return resolved.href;
      }
    } catch (_) {
      return null;
    }
    return null;
  }

  function getCanonicalUrl() {
    const href = queryAttr(['link[rel="canonical"]'], "href");
    return resolveUrl(href) || window.location.href;
  }

  function getLocalDateIso() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function flattenJsonLdNodes(node, out) {
    if (!node || typeof node !== "object") return;
    if (Array.isArray(node)) {
      for (const item of node) flattenJsonLdNodes(item, out);
      return;
    }
    out.push(node);
    if (Array.isArray(node["@graph"])) {
      flattenJsonLdNodes(node["@graph"], out);
    }
  }

  function extractJsonLd() {
    const result = {
      baslik: null,
      fiyat: null,
      liste_fiyat: null,
      satici: null,
      gorsel: null,
      kaynak_url: null
    };
    const scripts = document.querySelectorAll('script[type="application/ld+json"]');
    const nodes = [];
    for (const s of scripts) {
      try {
        const parsed = JSON.parse(s.textContent || "");
        flattenJsonLdNodes(parsed, nodes);
      } catch (_) {
        // Ignore malformed JSON-LD blocks
      }
    }

    const productNode = nodes.find((n) => {
      const t = n["@type"];
      if (Array.isArray(t)) return t.some((x) => String(x).toLowerCase() === "product");
      return String(t || "").toLowerCase() === "product";
    });
    if (!productNode) return result;

    result.baslik = cleanText(productNode.name || "");
    result.kaynak_url = resolveUrl(productNode.url || "");

    const img = productNode.image;
    if (typeof img === "string") {
      result.gorsel = resolveUrl(img);
    } else if (Array.isArray(img) && img.length > 0) {
      const first = typeof img[0] === "string" ? img[0] : img[0]?.url || img[0]?.contentUrl;
      result.gorsel = resolveUrl(first || "");
    } else if (img && typeof img === "object") {
      result.gorsel = resolveUrl(img.url || img.contentUrl || "");
    }

    const offersRaw = productNode.offers;
    const offersList = Array.isArray(offersRaw) ? offersRaw : offersRaw ? [offersRaw] : [];
    const pickOffer = offersList.find((o) => o && (o.price !== undefined || o.lowPrice !== undefined)) || offersList[0];
    if (pickOffer && typeof pickOffer === "object") {
      const rawPrice = pickOffer.price !== undefined ? pickOffer.price : pickOffer.lowPrice;
      result.fiyat = parsePrice(rawPrice, true);
      if (pickOffer.highPrice !== undefined) {
        const hp = parsePrice(pickOffer.highPrice, true);
        if (hp && result.fiyat && hp > result.fiyat) {
          result.liste_fiyat = hp;
        }
      }
      if (pickOffer.seller && typeof pickOffer.seller === "object") {
        result.satici = cleanText(pickOffer.seller.name || "");
      } else if (typeof pickOffer.seller === "string") {
        result.satici = cleanText(pickOffer.seller);
      }
    }

    return result;
  }

  function extractOpenGraph() {
    return {
      baslik: queryAttr(['meta[property="og:title"]', 'meta[name="twitter:title"]'], "content"),
      gorsel: resolveUrl(queryAttr(['meta[property="og:image"]', 'meta[name="twitter:image"]'], "content")),
      fiyat: parsePrice(queryAttr(['meta[property="product:price:amount"]', 'meta[property="og:price:amount"]'], "content"), true)
    };
  }

  function extractTrendyol() {
    const baslik = queryText([
      'h1[data-testid="product-title"]',
      "h1.pr-new-br",
      ".product-title h1",
      "h1"
    ]);

    const fiyatText = queryText([
      '[data-testid="price-current-price"]',
      ".price-view-price .prc-dsc",
      ".prc-dsc",
      ".campaign-price",
      ".prc-slg"
    ]);
    const listeText = queryText([
      '[data-testid="price-previous-price"]',
      ".price-view-price .prc-org",
      ".prc-org"
    ]);
    const satici = queryText([
      'a[data-testid="merchant-name"]',
      ".merchant-box-wrapper a.merchant-text",
      ".merchant-info-box a",
      ".seller-name-text"
    ]);
    const puanText = queryText([
      '[data-testid="merchant-score"]',
      ".sl-pn",
      ".merchant-score",
      ".seller-score-badge"
    ]);
    const kargoText = queryText([
      '[data-testid="cargo-badge"]',
      ".cargo-badge",
      ".free-cargo",
      ".shipping-fee"
    ]);
    const taksit = queryText([
      '[data-testid="installment-info"]',
      ".installment-info",
      ".campaign-installment"
    ]);
    const gorsel = resolveUrl(
      queryAttr(['img[data-testid="image"]', ".base-product-image img", ".product-slide img"], "src")
    );

    const hasOfficialBadge = Boolean(
      document.querySelector('[data-testid="official-seller-badge"], .official-seller-badge, .authorized-seller-badge')
    );
    const saticiLower = (satici || "").toLowerCase();
    const satici_turu =
      hasOfficialBadge || saticiLower === "trendyol" || /resmi\s*satıcı|yetkili\s*satıcı/i.test(satici || "")
        ? "resmi"
        : "pazaryeri";

    return {
      baslik,
      fiyat: parsePrice(fiyatText),
      liste_fiyat: parsePrice(listeText),
      satici,
      satici_turu,
      satici_puani: parseScore(puanText),
      kargo: parseShipping(kargoText),
      taksit,
      gorsel
    };
  }

  function extractHepsiburada() {
    const baslik = queryText([
      'h1[data-test-id="title"]',
      "h1#product-name",
      "h1"
    ]);
    const fiyatText = queryText([
      '[data-test-id="price-current-price"]',
      '[data-test-id="default-price"]',
      "#offering-price",
      'span[data-bind*="currentPriceBeforePoint"]'
    ]);
    const listeText = queryText([
      '[data-test-id="price-prev-price"]',
      "#originalPrice",
      'del[data-bind*="originalPrice"]',
      ".price-old"
    ]);
    const satici = queryText([
      '[data-test-id="merchant-name"]',
      ".seller-container a.merchant-name",
      "#merchant-name",
      'a[data-hbus*="Merchant"]'
    ]);
    const puanText = queryText([
      '[data-test-id="merchant-rating"]',
      ".merchant-rating",
      ".seller-point"
    ]);
    const kargoText = queryText([
      '[data-test-id="shipping-info"]',
      '[data-test-id="delivery-info"]',
      ".shipping-badge"
    ]);
    const taksit = queryText([
      '[data-test-id="installment-text"]',
      ".installment-option"
    ]);
    const gorsel = resolveUrl(
      queryAttr(['img#default-product-image', 'picture img[data-test-id="image"]', ".product-image-gallery img"], "src")
    );

    const hasOfficialBadge = Boolean(document.querySelector('[data-test-id="official-seller"]'));
    const saticiLower = (satici || "").trim().toLowerCase();
    const satici_turu =
      hasOfficialBadge || saticiLower === "hepsiburada" || /resmi\s*satıcı|yetkili\s*satıcı/i.test(satici || "")
        ? "resmi"
        : "pazaryeri";

    return {
      baslik,
      fiyat: parsePrice(fiyatText),
      liste_fiyat: parsePrice(listeText),
      satici,
      satici_turu,
      satici_puani: parseScore(puanText),
      kargo: parseShipping(kargoText),
      taksit,
      gorsel
    };
  }

  function extractAmazonTr() {
    const baslik = queryText(["#productTitle", "h1#title", "h1"]);

    let fiyatText = queryText([
      "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
      "#corePrice_feature_div .priceToPay .a-offscreen",
      ".a-price.apexPriceToPay .a-offscreen",
      "#priceblock_dealprice",
      "#priceblock_ourprice"
    ]);
    if (!fiyatText) {
      const whole = queryText(["#corePriceDisplay_desktop_feature_div .priceToPay .a-price-whole", ".priceToPay .a-price-whole"]);
      const frac = queryText(["#corePriceDisplay_desktop_feature_div .priceToPay .a-price-fraction", ".priceToPay .a-price-fraction"]);
      if (whole) {
        fiyatText = frac ? `${whole.replace(/[.,]+$/, "")},${frac}` : whole;
      }
    }

    const listeText = queryText([
      "#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen",
      "#corePrice_feature_div .basisPrice .a-offscreen",
      ".a-price.a-text-price .a-offscreen",
      "#listPrice"
    ]);

    let satici = queryText([
      "#sellerProfileTriggerId",
      '#tabular-buybox .tabular-buybox-text[tabular-attribute-name="Satıcı"] .tabular-buybox-text-message',
      '#tabular-buybox [tabular-attribute-name="Satıcı"]',
      "#merchantInfoFeature_feature_div .offer-display-feature-text-message"
    ]);
    if (!satici) {
      const merchantText = queryText(["#merchant-info"]);
      if (merchantText && /amazon\.com\.tr/i.test(merchantText)) {
        satici = "Amazon.com.tr";
      }
    }

    const kargoText = queryText([
      "#mir-layout-DELIVERY_BLOCK",
      "#deliveryBlockMessage",
      "#ourprice_shippingmessage"
    ]);
    let kargo = null;
    if (kargoText) {
      if (/ücretsiz\s*teslimat|bedava\s*kargo|ücretsiz\s*kargo/i.test(kargoText)) {
        kargo = 0;
      } else {
        const m = kargoText.match(/(\d[\d.,]*)\s*TL\s*teslimat/i);
        if (m) kargo = parsePrice(m[1]);
      }
    }

    const taksit = queryText([
      "#installmentCalculator_feature_div",
      "#inemi_feature_div"
    ]);

    const gorsel = resolveUrl(
      queryAttr(["#landingImage", "#imgBlkFront", "#main-image-container img"], "src")
    );

    const satici_turu = satici && /amazon\.com\.tr/i.test(satici) ? "resmi" : "pazaryeri";

    return {
      baslik,
      fiyat: parsePrice(fiyatText),
      liste_fiyat: parsePrice(listeText),
      satici,
      satici_turu,
      satici_puani: null,
      kargo,
      taksit,
      gorsel
    };
  }

  function extractAkakce() {
    const baslik = queryText([".pdt_v8 h1", 'h1[itemprop="name"]', "h1"]);
    const fiyatText = queryText([
      "#PL li:first-child .pt_v8",
      ".pl_v8 li:first-child .pt_v8",
      "#pd_v8 .pt_v8",
      ".pd_v8 .pt_v8",
      ".pt_v8"
    ]);
    const listeText = queryText([".pd_v8 .pt_v8_o", ".old-price"]);

    let satici = queryText([
      "#PL li:first-child .v_v8",
      ".pl_v8 li:first-child .v_v8",
      ".merchant_v8"
    ]);
    if (!satici) {
      satici = queryAttr([
        "#PL li:first-child .v_v8 img",
        ".pl_v8 li:first-child .v_v8 img"
      ], "alt");
    }

    const kargoText = queryText([
      "#PL li:first-child .k_v8",
      ".pl_v8 li:first-child .k_v8"
    ]);

    const gorsel = resolveUrl(
      queryAttr([".pd_v8 .img_w img", '#pd_v8 img[itemprop="image"]'], "src")
    );

    const saticiLower = (satici || "").toLowerCase();
    const satici_turu =
      /amazon\.com\.tr|mediamarkt|teknosa|vatan|hepsiburada|resmi/i.test(saticiLower)
        ? "resmi"
        : "pazaryeri";

    return {
      baslik,
      fiyat: parsePrice(fiyatText),
      liste_fiyat: parsePrice(listeText),
      satici,
      satici_turu,
      satici_puani: null,
      kargo: parseShipping(kargoText),
      taksit: null,
      gorsel
    };
  }

  function extractMediaMarkt() {
    const baslik = queryText(['h1[data-test="product-title"]', "h1"]);
    const fiyatText = queryText([
      '[data-test="branded-price-whole-value"]',
      '[data-test="product-price"]',
      '[data-test="mms-price"]'
    ]) || queryAttr(['meta[itemprop="price"]'], "content");

    const listeText = queryText([
      '[data-test="branded-price-strike-through-value"]',
      '[data-test="strike-price"]',
      "del"
    ]);

    const mpSeller = queryText(['[data-test="marketplace-seller"]']);
    const satici = mpSeller || "MediaMarkt";
    const satici_turu = mpSeller ? "pazaryeri" : "resmi";

    const kargoText = queryText(['[data-test="delivery-cost"]']);
    const taksit = queryText(['[data-test="financing-info"]']);
    const gorsel = resolveUrl(
      queryAttr(['[data-test="product-image"] img', 'img[data-test="product-image"]'], "src")
    );

    return {
      baslik,
      fiyat: parsePrice(fiyatText),
      liste_fiyat: parsePrice(listeText),
      satici,
      satici_turu,
      satici_puani: null,
      kargo: parseShipping(kargoText),
      taksit,
      gorsel
    };
  }

  function extractProduct() {
    const host = window.location.hostname.toLowerCase();
    const jsonLd = extractJsonLd();
    const og = extractOpenGraph();

    let site = {
      baslik: null,
      fiyat: null,
      liste_fiyat: null,
      satici: null,
      satici_turu: "pazaryeri",
      satici_puani: null,
      kargo: null,
      taksit: null,
      gorsel: null
    };

    if (host.includes("trendyol.com")) {
      site = extractTrendyol();
    } else if (host.includes("hepsiburada.com")) {
      site = extractHepsiburada();
    } else if (host.includes("amazon.com.tr")) {
      site = extractAmazonTr();
    } else if (host.includes("akakce.com")) {
      site = extractAkakce();
    } else if (host.includes("mediamarkt.com.tr")) {
      site = extractMediaMarkt();
    }

    const kaynak_url = getCanonicalUrl() || jsonLd.kaynak_url || window.location.href;
    const is_search_url =
      SEARCH_URL_RE.test(window.location.href) || SEARCH_URL_RE.test(kaynak_url || "");

    const fiyat = site.fiyat ?? jsonLd.fiyat ?? og.fiyat ?? null;
    let liste_fiyat = site.liste_fiyat ?? jsonLd.liste_fiyat ?? null;
    if (liste_fiyat !== null && fiyat !== null && liste_fiyat <= fiyat) {
      liste_fiyat = null;
    }

    const satici = site.satici ?? jsonLd.satici ?? null;
    const baslik = site.baslik ?? jsonLd.baslik ?? og.baslik ?? null;
    const gorsel = site.gorsel ?? jsonLd.gorsel ?? og.gorsel ?? null;

    return {
      baslik,
      kaynak_url,
      is_search_url,
      fiyat,
      liste_fiyat,
      satici,
      satici_turu: site.satici_turu === "resmi" ? "resmi" : "pazaryeri",
      satici_puani: site.satici_puani ?? null,
      kargo: site.kargo ?? null,
      taksit: site.taksit ?? null,
      gorsel,
      tarih: getLocalDateIso()
    };
  }

  window.__satinalirkenExtract = extractProduct;
  return extractProduct();
})();
