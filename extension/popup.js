"use strict";

const RECEIVER_BASE = "http://127.0.0.1:18765";
const ALLOWED_SELLER_TYPES = new Set(["resmi", "yetkili", "pazaryeri", "magaza"]);

function normalizeSellerType(rawType) {
  return ALLOWED_SELLER_TYPES.has(rawType) ? rawType : "pazaryeri";
}

const state = {
  extracted: null,
  receiverOnline: false,
  tabUrl: ""
};

const els = {
  receiverStatus: document.getElementById("receiver-status"),
  receiverStatusText: document.getElementById("receiver-status-text"),
  searchWarning: document.getElementById("search-warning"),
  feedbackBanner: document.getElementById("feedback-banner"),
  feedbackText: document.getElementById("feedback-text"),
  priceDisplay: document.getElementById("price-display"),
  listPriceDisplay: document.getElementById("list-price-display"),
  dateDisplay: document.getElementById("date-display"),
  sellerDisplay: document.getElementById("seller-display"),
  sellerTypeDisplay: document.getElementById("seller-type-display"),
  sellerScoreWarning: document.getElementById("seller-score-warning"),
  sellerScoreText: document.getElementById("seller-score-text"),
  shippingDisplay: document.getElementById("shipping-display"),
  installmentDisplay: document.getElementById("installment-display"),
  urlDisplay: document.getElementById("url-display"),
  baslikInput: document.getElementById("baslik-input"),
  urunIdInput: document.getElementById("urun-id-input"),
  kategoriSelect: document.getElementById("kategori-select"),
  kategoriManual: document.getElementById("kategori-manual"),
  notInput: document.getElementById("not-input"),
  btnCopy: document.getElementById("btn-copy"),
  btnSave: document.getElementById("btn-save"),
  btnWatch: document.getElementById("btn-watch")
};

function slugifyId(text) {
  const trMap = {
    ç: "c", Ç: "c", ğ: "g", Ğ: "g", ı: "i", İ: "i",
    ö: "o", Ö: "o", ş: "s", Ş: "s", ü: "u", Ü: "u"
  };
  const normalized = String(text || "")
    .replace(/[çÇğĞıİöÖşŞüÜ]/g, (ch) => trMap[ch] || ch)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return (normalized.slice(0, 48).replace(/-+$/g, "")) || "urun";
}

function formatTry(num) {
  if (typeof num !== "number" || !Number.isFinite(num) || num <= 0) return "veri yok";
  return `${num.toLocaleString("tr-TR", { maximumFractionDigits: 2 })} TL`;
}

function showFeedback(type, message) {
  els.feedbackBanner.className = `banner visible ${type}`;
  els.feedbackText.textContent = message;
}

function clearFeedback() {
  els.feedbackBanner.className = "banner";
  els.feedbackText.textContent = "";
}

function getSelectedCategory() {
  const val = els.kategoriSelect.value;
  if (val && val !== "__manual__") {
    return val.trim();
  }
  return els.kategoriManual.value.trim();
}

function updateManualVisibility() {
  const manualMode = els.kategoriSelect.value === "__manual__";
  els.kategoriManual.hidden = !manualMode;
}

function refreshButtonStates() {
  const data = state.extracted;
  const isSearch = Boolean(data && data.is_search_url);
  const hasPrice = Boolean(data && typeof data.fiyat === "number" && data.fiyat > 0);
  const hasHttpUrl = Boolean(data && data.kaynak_url && /^https?:\/\//i.test(data.kaynak_url));

  els.btnCopy.disabled = !hasPrice || !hasHttpUrl || isSearch;
  els.btnSave.disabled = !state.receiverOnline || !hasPrice || !hasHttpUrl || isSearch;
  els.btnWatch.disabled = !state.receiverOnline || !hasHttpUrl || isSearch;
}

function buildObservation() {
  const d = state.extracted;
  if (!d) {
    throw new Error("Ürün verisi okunamadı.");
  }
  if (d.is_search_url) {
    throw new Error("Arama sayfası URL'si kaydedilemez.");
  }
  if (typeof d.fiyat !== "number" || !Number.isFinite(d.fiyat) || d.fiyat <= 0) {
    throw new Error("Geçerli bir ürün fiyatı bulunamadı.");
  }

  const rawId = els.urunIdInput.value.trim() || slugifyId(els.baslikInput.value);
  const urunId = slugifyId(rawId);
  els.urunIdInput.value = urunId;

  let hostFallback = "Bilinmeyen Satıcı";
  try {
    hostFallback = new URL(d.kaynak_url).hostname.replace(/^www\./, "");
  } catch (_) {
    // Keep default fallback
  }

  const obs = {
    urun_id: urunId,
    tarih: d.tarih,
    satici: d.satici || hostFallback,
    satici_turu: normalizeSellerType(d.satici_turu),
    satici_puani: typeof d.satici_puani === "number" ? d.satici_puani : null,
    fiyat: d.fiyat,
    liste_fiyat: typeof d.liste_fiyat === "number" && d.liste_fiyat > 0 ? d.liste_fiyat : null,
    kargo: typeof d.kargo === "number" && d.kargo >= 0 ? d.kargo : null,
    taksit: null,
    kaynak_url: d.kaynak_url,
    kanit_turu: "browser"
  };

  const userNot = els.notInput.value.trim();
  if (userNot) {
    obs.not = userNot;
  }
  return obs;
}

function renderExtracted(data) {
  state.extracted = data;

  if (!data) {
    showFeedback("err", "Sayfadan ürün bilgisi okunamadı.");
    refreshButtonStates();
    return;
  }

  els.searchWarning.classList.toggle("visible", Boolean(data.is_search_url));

  els.priceDisplay.textContent = formatTry(data.fiyat);
  els.priceDisplay.classList.toggle("muted", !(typeof data.fiyat === "number" && data.fiyat > 0));
  els.listPriceDisplay.textContent =
    typeof data.liste_fiyat === "number" && data.liste_fiyat > 0 ? formatTry(data.liste_fiyat) : "";
  els.dateDisplay.textContent = data.tarih || "";

  els.sellerDisplay.textContent = data.satici ? `Satıcı: ${data.satici}` : "Satıcı: veri yok";
  const sellerType = normalizeSellerType(data.satici_turu);
  els.sellerTypeDisplay.textContent = sellerType;
  els.sellerTypeDisplay.classList.toggle("resmi", sellerType === "resmi" || sellerType === "yetkili");

  if (typeof data.satici_puani === "number" && data.satici_puani < 9.0) {
    els.sellerScoreWarning.hidden = false;
    els.sellerScoreText.textContent = `Satıcı Puanı Düşük (${data.satici_puani.toFixed(1)}/10)`;
  } else {
    els.sellerScoreWarning.hidden = true;
  }

  if (data.kargo === 0) {
    els.shippingDisplay.textContent = "Ücretsiz";
    els.shippingDisplay.classList.remove("muted");
  } else if (typeof data.kargo === "number" && data.kargo > 0) {
    els.shippingDisplay.textContent = formatTry(data.kargo);
    els.shippingDisplay.classList.remove("muted");
  } else {
    els.shippingDisplay.textContent = "veri yok";
    els.shippingDisplay.classList.add("muted");
  }

  els.installmentDisplay.textContent = data.taksit || "veri yok";
  els.installmentDisplay.classList.toggle("muted", !data.taksit);

  els.urlDisplay.textContent = data.kaynak_url || "";
  els.urlDisplay.title = data.kaynak_url || "";

  els.baslikInput.value = data.baslik || "";
  els.urunIdInput.value = slugifyId(data.baslik || "");
  if (data.taksit && !els.notInput.value) {
    els.notInput.value = `Taksit: ${data.taksit}`;
  }

  refreshButtonStates();
}

async function fetchCategories() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 1500);
  try {
    const res = await fetch(`${RECEIVER_BASE}/kategoriler`, { signal: controller.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const payload = await res.json();
    const list = Array.isArray(payload.kategoriler) ? payload.kategoriler : [];

    state.receiverOnline = true;
    els.receiverStatus.className = "status-pill online";
    els.receiverStatusText.textContent = "Alıcı Bağlı";

    els.kategoriSelect.innerHTML = "";
    for (const cat of list) {
      const opt = document.createElement("option");
      opt.value = cat;
      opt.textContent = cat;
      els.kategoriSelect.appendChild(opt);
    }
    const manualOpt = document.createElement("option");
    manualOpt.value = "__manual__";
    manualOpt.textContent = "Manuel kategori gir...";
    els.kategoriSelect.appendChild(manualOpt);

    if (list.length > 0) {
      els.kategoriSelect.value = list[0];
    } else {
      els.kategoriSelect.value = "__manual__";
    }
    updateManualVisibility();
  } catch (_) {
    state.receiverOnline = false;
    els.receiverStatus.className = "status-pill offline";
    els.receiverStatusText.textContent = "Çevrimdışı";
    els.kategoriSelect.value = "__manual__";
    updateManualVisibility();
  } finally {
    clearTimeout(timer);
    refreshButtonStates();
  }
}

async function handleCopyJsonl() {
  clearFeedback();
  try {
    const obs = buildObservation();
    const line = JSON.stringify(obs);
    await navigator.clipboard.writeText(line);
    showFeedback("ok", "JSONL satırı panoya kopyalandı.");
  } catch (err) {
    showFeedback("err", err.message || "Panoya kopyalanamadı.");
  }
}

async function handleSaveToFolder() {
  clearFeedback();
  const kategori = getSelectedCategory();
  if (!kategori) {
    showFeedback("warn", "Lütfen bir kategori seçin veya yazın.");
    return;
  }
  try {
    const obs = buildObservation();
    els.btnSave.disabled = true;
    const res = await fetch(`${RECEIVER_BASE}/gozlem`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kategori, gozlem: obs })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    showFeedback("ok", `Kaydedildi: data/${kategori}/fiyat_gozlemleri.jsonl`);
  } catch (err) {
    showFeedback("err", err.message || "Klasöre kaydedilemedi.");
  } finally {
    refreshButtonStates();
  }
}

async function handleTelegramWatch() {
  clearFeedback();
  const d = state.extracted;
  if (!d || !d.kaynak_url) {
    showFeedback("err", "Geçerli ürün URL'si bulunamadı.");
    return;
  }
  if (d.is_search_url) {
    showFeedback("warn", "Arama sayfası URL'si takibe alınamaz.");
    return;
  }
  const kategori = getSelectedCategory() || "genel";
  const baslik = els.baslikInput.value.trim();

  try {
    els.btnWatch.disabled = true;
    const res = await fetch(`${RECEIVER_BASE}/takip`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: d.kaynak_url,
        product_name: baslik,
        category: kategori
      })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    showFeedback("ok", `Takibe alındı: ${data.item.id}`);
  } catch (err) {
    showFeedback("err", err.message || "Takibe eklenemedi.");
  } finally {
    refreshButtonStates();
  }
}

async function init() {
  els.kategoriSelect.addEventListener("change", updateManualVisibility);
  els.btnCopy.addEventListener("click", handleCopyJsonl);
  els.btnSave.addEventListener("click", handleSaveToFolder);
  els.btnWatch.addEventListener("click", handleTelegramWatch);

  const receiverPromise = fetchCategories();

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id || !tab.url || !/^https?:\/\//i.test(tab.url)) {
      showFeedback("warn", "Yalnızca http:// veya https:// ürün sayfalarında çalışır.");
      refreshButtonStates();
      await receiverPromise;
      return;
    }
    state.tabUrl = tab.url;
    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content/extractors.js"]
    });
    const extracted = results && results[0] ? results[0].result : null;
    renderExtracted(extracted);
  } catch (err) {
    showFeedback("err", `Sayfa okunamadı: ${err.message || err}`);
    refreshButtonStates();
  }

  await receiverPromise;
}

document.addEventListener("DOMContentLoaded", init);
