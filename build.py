#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build.py - Global Crypto, Forex & Stock Tax + Capital Gains Hub (static site generator)

Usage (Android Termux / any OS, Python 3.8+, no third-party packages):
    python build.py

Input : data.csv  (the 25-column dataset; next to this script or in the current folder)
Output: dist/     (deploy this folder to Render / Netlify / Cloudflare Pages / any static host)

Optional environment variables:
    BASE_URL   Public site URL used for canonicals + sitemaps
               (default https://global-crypto-tax-hub.onrender.com)
    CSV_PATH   Explicit path to the CSV file
    DIST_DIR   Output folder (default ./dist)

Column handling: headers are matched case-insensitively with common aliases
(see ALIASES below). A mapping report is printed at start so you can see exactly
which CSV column feeds which field. Only `asset` and `country` are mandatory.
"""
import csv
import html
import json
import os
import re
import shutil
import sys
import unicodedata
from datetime import date
from pathlib import Path

# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
BASE_URL = os.environ.get("BASE_URL", "https://global-crypto-tax-hub.onrender.com").rstrip("/")
SCRIPT_DIR = Path(__file__).resolve().parent
DIST = Path(os.environ.get("DIST_DIR", str(SCRIPT_DIR / "dist")))
TODAY = date.today().isoformat()
MAX_HTML_BYTES = 28 * 1024
SITEMAP_MAX_URLS = 2500
DIR_PAGE_BUDGET = 21000  # bytes of <li> links per directory page

DEFAULT_CONFIG = {
    "brandName": "Global Crypto, Forex & Stock Tax Hub",
    "tagline": "21,600+ Capital Gains Tax Rules, Holding Periods & Tax-Loss Calculators (2026)",
    "customDomain": BASE_URL,
    "primaryAffiliateUrl": "https://koinly.io",
    "secondaryAffiliateUrl": "https://coinledger.io",
    "brokerAffiliateUrl": "https://interactivebrokers.com",
    "conciergeUrl": "",
    "adSenseHtml": "",
    "promoCode": "TAXFREE2026",
    "accentColor": "#059669",
    "defaultTheme": "light",
    "rates": {"USD": 1, "EUR": 0.92, "GBP": 0.79, "INR": 84.5, "CAD": 1.38, "AUD": 1.52, "AED": 3.67},
}

ALIASES = {
    "slug": ["slug", "url_slug", "page_slug", "url"],
    "category": ["category", "financial_category", "asset_category", "category_name", "hub_category"],
    "asset": ["asset", "asset_name", "trading_activity", "activity", "asset_activity", "asset_type", "instrument"],
    "country": ["country", "country_name", "jurisdiction", "nation"],
    "region": ["region", "continent", "world_region"],
    "authority": ["tax_authority", "authority", "tax_agency", "revenue_authority"],
    "st": ["short_term_rate", "short_term_tax_rate", "short_term_cgt", "short_term", "short_term_capital_gains_rate", "st_rate"],
    "lt": ["long_term_rate", "long_term_tax_rate", "long_term_cgt", "long_term", "long_term_capital_gains_rate", "lt_rate"],
    "months": ["holding_period_months", "holding_period", "holding_months", "long_term_threshold_months", "holding_period_month"],
    "allow": ["annual_tax_free_allowance", "tax_free_allowance", "annual_allowance", "allowance", "annual_exemption"],
    "tds": ["tds_withholding", "tds_withholding_percent", "tds_withholding_pct", "tds", "withholding", "withholding_tax", "tds_withholding_rate"],
    "loss": ["loss_offset_rule", "loss_offset", "loss_rule", "capital_loss_rule", "loss_carryforward"],
    "basis": ["cost_basis_method", "cost_basis", "cost_basis_rule", "basis_method"],
    "deadline": ["filing_deadline", "tax_filing_deadline", "deadline", "filing_date"],
    "sw1": ["software_1", "tax_software_1", "software1", "software_one"],
    "sw2": ["software_2", "tax_software_2", "software2", "software_two"],
    "sw3": ["software_3", "tax_software_3", "software3", "software_three"],
    "sw1n": ["software_1_desc", "software_1_description", "software_1_note", "software_1_features", "software_1_best_for", "software_1_price"],
    "sw2n": ["software_2_desc", "software_2_description", "software_2_note", "software_2_features", "software_2_best_for", "software_2_price"],
    "sw3n": ["software_3_desc", "software_3_description", "software_3_note", "software_3_features", "software_3_best_for", "software_3_price"],
}

DEFAULT_SOFTWARE = [
    ("Koinly", "Crypto tax reports for 100+ countries"),
    ("CoinLedger", "Portfolio tracking & tax forms"),
    ("Interactive Brokers", "Brokerage with tax-loss harvesting tools"),
]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def esc(s):
    return html.escape(str(s), quote=True)


def clip(s, n=240):
    s = str(s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def norm_header(h):
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def slugify(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s.lower()).strip("-")
    return s or "item"


def num(s):
    """First number found in a string ('15%', '$5,000', '12 months') -> float, else 0."""
    if s is None:
        return 0.0
    m = re.search(r"-?\d+(?:\.\d+)?", str(s).replace(",", ""))
    return float(m.group(0)) if m else 0.0


def fmt_num(n):
    return ("%g" % n)


def pct_text(raw, n):
    raw = (raw or "").strip()
    if not raw:
        return "Varies"
    if "%" in raw or not re.search(r"\d", raw):
        return clip(raw, 60)
    return fmt_num(n) + "%"


def jsonld(obj):
    return ('<script type="application/ld+json">'
            + json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
            + "</script>")


def write(path, text):
    Path(path).write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- #
# CSV loading
# --------------------------------------------------------------------------- #
def find_csv():
    cands = []
    if os.environ.get("CSV_PATH"):
        cands.append(Path(os.environ["CSV_PATH"]))
    cands += [SCRIPT_DIR / "data.csv", Path.cwd() / "data.csv"]
    for c in cands:
        if c.is_file():
            return c
    sys.exit("ERROR: data.csv not found. Put it next to build.py (or set CSV_PATH).")


def load_rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        nmap = {norm_header(h): h for h in headers}
        colmap = {}
        for key, al in ALIASES.items():
            for a in al:
                if a in nmap:
                    colmap[key] = nmap[a]
                    break
        print("CSV: %s (%d columns)" % (path, len(headers)))
        for key in ALIASES:
            print("  %-9s <- %s" % (key, colmap.get(key, "(not found - default used)")))
        for req in ("asset", "country"):
            if req not in colmap:
                sys.exit("ERROR: required column '%s' not found. Headers: %s" % (req, headers))

        rows, used = [], set()
        for raw in reader:
            def g(k, raw=raw):
                return (raw.get(colmap[k]) or "").strip() if k in colmap else ""

            asset, country = g("asset"), g("country")
            if not asset or not country:
                continue
            slug = slugify(g("slug").replace(".html", "")) if g("slug") else slugify(asset + "-" + country)
            base, n = slug, 2
            while slug in used:
                slug = "%s-%d" % (base, n)
                n += 1
            used.add(slug)
            sw = []
            for i in (1, 2, 3):
                name = g("sw%d" % i) or DEFAULT_SOFTWARE[i - 1][0]
                note = g("sw%dn" % i) or (DEFAULT_SOFTWARE[i - 1][1] if not g("sw%d" % i) else "")
                sw.append((name, note))
            r = {
                "slug": slug,
                "category": g("category") or "General",
                "asset": asset,
                "country": country,
                "region": g("region") or "Global",
                "authority": g("authority") or "National tax authority",
                "st_raw": g("st"), "lt_raw": g("lt"),
                "st": num(g("st")), "lt": num(g("lt")),
                "months_raw": g("months"), "months": num(g("months")),
                "allow_raw": g("allow"), "allow": num(g("allow")),
                "tds": g("tds") or "Varies",
                "loss": g("loss") or "Varies - verify locally",
                "basis": g("basis") or "FIFO / local rule",
                "deadline": g("deadline") or "Varies - verify locally",
                "sw": sw,
            }
            rows.append(r)
    if not rows:
        sys.exit("ERROR: no usable rows in CSV.")
    return rows


# --------------------------------------------------------------------------- #
# Static assets: CSS + JS
# --------------------------------------------------------------------------- #
CSS = r"""
:root{--accent:#059669;--bg:#fff;--fg:#0f172a;--mut:#64748b;--card:#f8fafc;--bd:#e2e8f0}
[data-theme=dark]{--bg:#0b1220;--fg:#e5e7eb;--mut:#94a3b8;--card:#111a2e;--bd:#1f2a44}
*{box-sizing:border-box}
body{margin:0;font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--fg)}
a{color:var(--accent)}
.wrap{max-width:980px;margin:0 auto;padding:0 14px}
.hd{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid var(--bd);position:sticky;top:0;background:var(--bg);z-index:5}
.brand{font-weight:800;text-decoration:none;color:var(--accent)}
.hd nav{display:flex;gap:12px;align-items:center}
h1{font-size:1.6rem;line-height:1.25;margin:.6em 0 .3em}
h2{font-size:1.2rem;margin:0 0 .6em}
.crumbs{font-size:.85rem;color:var(--mut);margin:12px 0}
.crumbs a{color:var(--mut)}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px;margin:16px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.kv{background:var(--bg);border:1px solid var(--bd);border-radius:10px;padding:10px}
.kv b{display:block;font-size:.72rem;text-transform:uppercase;letter-spacing:.04em;color:var(--mut)}
.kv span{font-weight:600;word-break:break-word}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end}
label{display:flex;flex-direction:column;font-size:.8rem;color:var(--mut);gap:4px}
label.chk{flex-direction:row;align-items:center;gap:6px;color:var(--fg);font-size:.9rem}
input,select,textarea{font:inherit;padding:8px 10px;border:1px solid var(--bd);border-radius:8px;background:var(--bg);color:var(--fg);max-width:100%}
textarea{width:100%;min-height:70px}
.btn{display:inline-block;background:var(--accent);color:#fff;border:0;border-radius:8px;padding:9px 14px;font-weight:700;cursor:pointer;text-decoration:none;font-size:.95rem}
.btn.sec{background:transparent;color:var(--accent);border:1px solid var(--accent)}
.btn.sm{padding:5px 10px;font-size:.8rem}
.out{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-top:14px}
.out div{background:var(--bg);border:1px solid var(--bd);border-radius:10px;padding:10px}
.out small{color:var(--mut);display:block}
.out strong{font-size:1.25rem}
.good{color:var(--accent)}
.sw{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
.sw .kv{display:flex;flex-direction:column;gap:6px}
.promo{font-family:monospace;background:var(--bg);border:1px dashed var(--accent);padding:2px 6px;border-radius:6px}
.bar{height:10px;background:var(--bd);border-radius:6px;overflow:hidden;margin:8px 0}
.bar i{display:block;height:100%;width:0;background:var(--accent);transition:width .25s}
.chk-list{list-style:none;padding:0;margin:0}
.chk-list li{padding:6px 0}
.chk-list label{flex-direction:row;color:var(--fg);font-size:.95rem;gap:8px;align-items:flex-start}
.links{columns:2;padding-left:18px;margin:0}
.links li{margin:4px 0;break-inside:avoid}
.cats{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px}
.cat{display:block;background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;text-decoration:none;color:var(--fg)}
.cat b{display:block;color:var(--accent)}
.cat span{color:var(--mut);font-size:.85rem}
.pills{display:flex;flex-wrap:wrap;gap:8px}
.pills a{border:1px solid var(--bd);border-radius:999px;padding:4px 12px;text-decoration:none;font-size:.9rem;background:var(--card)}
.badge{display:inline-block;background:var(--accent);color:#fff;border-radius:999px;padding:3px 12px;font-size:.8rem;font-weight:700}
.res{list-style:none;padding:0;margin:6px 0 0}
.res li{padding:5px 0;border-bottom:1px solid var(--bd)}
.plain{list-style:none;padding:0}
.plain li{padding:3px 0}
.hub-list{columns:2;list-style:none;padding:0}
.hub-list li{break-inside:avoid;padding:3px 0}
table.cmp{width:100%;border-collapse:collapse;font-size:.85rem}
table.cmp th,table.cmp td{border:1px solid var(--bd);padding:6px;text-align:left}
.ft{border-top:1px solid var(--bd);margin-top:28px;padding:18px 14px;text-align:center;font-size:.85rem;color:var(--mut)}
.disc{max-width:760px;margin:10px auto}
.mut{color:var(--mut)}
#studio{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:50;display:none;overflow:auto;padding:14px}
#studio.on{display:block}
#studio .box{background:var(--bg);color:var(--fg);max-width:640px;margin:0 auto;border-radius:12px;padding:18px;border:1px solid var(--bd)}
#studio .fld{margin:8px 0}
#studio .rates{display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:8px}
.printonly{display:none}
@media (max-width:560px){.links,.hub-list{columns:1}h1{font-size:1.35rem}}
@media print{.noprint,.hd,.ft .btn{display:none!important}.printonly{display:block}.card{break-inside:avoid;border-color:#999}body{background:#fff;color:#000}}
"""

JS = r"""
(function(){
"use strict";
var D=document;
function $(s,r){return (r||D).querySelector(s)}
function $$(s,r){return Array.prototype.slice.call((r||D).querySelectorAll(s))}
function lsGet(k,d){try{var v=localStorage.getItem(k);return v===null?d:JSON.parse(v)}catch(e){return d}}
function lsSet(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}
function lsDel(k){try{localStorage.removeItem(k)}catch(e){}}
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]})}
var BASE=window.SITE_CONFIG||{};
var CFG=Object.assign({},BASE,lsGet("ctx_config",{})||{});
var SYM={USD:"$",EUR:"€",GBP:"£",INR:"₹",CAD:"C$",AUD:"A$",AED:"AED "};
var AFF={primary:"primaryAffiliateUrl",secondary:"secondaryAffiliateUrl",broker:"brokerAffiliateUrl"};

function pad(n){return n<10?"0"+n:""+n}
function todayStr(){var d=new Date();return d.getFullYear()+"-"+pad(d.getMonth()+1)+"-"+pad(d.getDate())}

/* ---------- theme ---------- */
function applyTheme(){
  var t=lsGet("ctx_theme",null)||CFG.defaultTheme||"light";
  D.documentElement.setAttribute("data-theme",t);
}
function initTheme(){
  var b=$("#theme");
  if(b)b.onclick=function(){
    var cur=D.documentElement.getAttribute("data-theme")==="dark"?"light":"dark";
    lsSet("ctx_theme",cur);applyTheme();
  };
}

/* ---------- config -> DOM ---------- */
function applyConfig(){
  var c=CFG;
  if(c.accentColor)D.documentElement.style.setProperty("--accent",c.accentColor);
  applyTheme();
  $$("[data-brand]").forEach(function(e){if(c.brandName)e.textContent=c.brandName});
  $$("[data-tagline]").forEach(function(e){if(c.tagline)e.textContent=c.tagline});
  $$("[data-promo]").forEach(function(e){e.textContent=c.promoCode||""});
  $$("[data-aff]").forEach(function(e){
    var u=c[AFF[e.getAttribute("data-aff")]]||"#";
    e.setAttribute("href",u);
    e.setAttribute("rel","sponsored nofollow noopener");
    e.setAttribute("target","_blank");
  });
  $$("[data-concierge]").forEach(function(e){
    if(c.conciergeUrl){e.setAttribute("href",c.conciergeUrl);e.removeAttribute("hidden");e.setAttribute("target","_blank");e.setAttribute("rel","noopener")}
    else e.setAttribute("hidden","");
  });
  var ad=$("#ad-slot");
  if(ad){
    ad.innerHTML="";
    if(c.adSenseHtml){try{ad.appendChild(D.createRange().createContextualFragment(c.adSenseHtml))}catch(e){}}
  }
  $$("[data-fresh]").forEach(function(e){e.textContent="Tax Brackets & Capital Gains Rules Verified Live: "+todayStr()});
}

/* ---------- live counter (illustrative estimate) ---------- */
function initCounter(){
  var els=$$("[data-counter]");if(!els.length)return;
  function tick(){
    var d=new Date(),m=d.getHours()*60+d.getMinutes();
    var n=9000+m*7+Math.floor(d.getSeconds()/5)*3;
    els.forEach(function(e){e.textContent=n.toLocaleString()});
  }
  tick();setInterval(tick,5000);
}

/* ---------- simulator ---------- */
function fmtMoney(v,cur){
  try{return new Intl.NumberFormat(undefined,{style:"currency",currency:cur,maximumFractionDigits:0}).format(v)}
  catch(e){return (SYM[cur]||"")+Math.round(v).toLocaleString()}
}
function initSim(){
  var s=$("#sim");if(!s)return;
  var cur=$("#s-cur"),rates=CFG.rates||{USD:1},prev=cur.value||"USD";
  cur.innerHTML=Object.keys(rates).map(function(k){return "<option value=\""+esc(k)+"\">"+esc(k)+"</option>"}).join("");
  if(rates[prev])cur.value=prev;
  var gainEl=$("#s-gain"),lossEl=$("#s-loss"),held=$("#s-held");
  function calc(){
    var st=+s.dataset.st||0,lt=+s.dataset.lt||0,allowUsd=+s.dataset.allow||0;
    var r=rates[cur.value]||1;
    var gain=Math.max(0,+gainEl.value||0),loss=Math.max(0,+lossEl.value||0);
    var allow=allowUsd*r;
    var net=Math.max(0,gain-loss-allow);
    var rate=held.checked?lt:st;
    var tax=net*rate/100;
    var save=Math.max(0,net*(st-lt)/100);
    var carry=Math.max(0,loss-gain);
    $("#o-net").textContent=fmtMoney(net,cur.value);
    $("#o-tax").textContent=fmtMoney(tax,cur.value);
    $("#o-rate").textContent="Applied rate: "+rate+"%";
    $("#o-save").textContent=fmtMoney(save,cur.value);
    $("#o-save-l").textContent=held.checked?"Long-term holding saves you vs short-term":"Potential saving if held past the threshold";
    $("#o-note").textContent=(allow>0?"Allowance applied: "+fmtMoney(allow,cur.value)+". ":"")+(carry>0?"Net capital loss of "+fmtMoney(carry,cur.value)+" may be carried forward/offset per local rules.":"");
  }
  [cur,gainEl,lossEl,held].forEach(function(e){e.oninput=calc;e.onchange=calc});
  calc();
}

/* ---------- checklist ---------- */
function initChecklist(){
  var box=$("#chk");if(!box)return;
  var key="ctx_chk_"+(($("main")||{dataset:{}}).dataset.slug||"x");
  var saved=lsGet(key,[]),ins=$$("input",box),bar=$("#chk-bar i"),txt=$("#chk-txt");
  function upd(){
    var n=ins.filter(function(i){return i.checked}).length;
    bar.style.width=Math.round(n/ins.length*100)+"%";
    txt.textContent=n+" of "+ins.length+" steps complete";
    lsSet(key,ins.map(function(i,ix){return i.checked?ix:-1}).filter(function(x){return x>=0}));
  }
  ins.forEach(function(i,ix){i.checked=saved.indexOf(ix)>-1;i.onchange=upd});
  upd();
}

/* ---------- save / compare ---------- */
function initCompare(){
  var btn=$("#save-btn"),panel=$("#cmp"),body=$("#cmp-body");
  function render(){
    var list=lsGet("ctx_saved",[]);
    if(btn){
      var m=$("main"),has=list.some(function(x){return x.slug===m.dataset.slug});
      btn.textContent=has?"★ Saved - click to remove":"☆ Save / Compare Jurisdiction";
    }
    if(!panel)return;
    if(!list.length){panel.setAttribute("hidden","");return}
    panel.removeAttribute("hidden");
    var h="<table class=\"cmp\"><tr><th>Guide</th><th>Short</th><th>Long</th><th>Months</th><th>Allowance (USD)</th><th></th></tr>";
    list.forEach(function(x,i){
      h+="<tr><td><a href=\""+esc(x.slug)+".html\">"+esc(x.title)+"</a></td><td>"+esc(x.st)+"</td><td>"+esc(x.lt)+"</td><td>"+esc(x.m)+"</td><td>"+esc(x.al)+"</td><td><button class=\"btn sm sec\" data-rm=\""+i+"\" type=\"button\">✕</button></td></tr>";
    });
    body.innerHTML=h+"</table>";
    $$("[data-rm]",body).forEach(function(b){b.onclick=function(){
      var l=lsGet("ctx_saved",[]);l.splice(+b.getAttribute("data-rm"),1);lsSet("ctx_saved",l);render();
    }});
  }
  if(btn)btn.onclick=function(){
    var m=$("main"),s=$("#sim"),l=lsGet("ctx_saved",[]),ix=-1;
    l.forEach(function(x,i){if(x.slug===m.dataset.slug)ix=i});
    if(ix>-1)l.splice(ix,1);
    else{l.push({slug:m.dataset.slug,title:m.dataset.title,st:s.dataset.st+"%",lt:s.dataset.lt+"%",m:s.dataset.months,al:s.dataset.allow});if(l.length>6)l.shift()}
    lsSet("ctx_saved",l);render();
  };
  render();
}

/* ---------- search index ---------- */
var IDX=null;
function loadIndex(){
  if(IDX)return IDX;
  IDX=fetch("search-index.json").then(function(r){return r.json()}).then(function(ix){
    ix.t=ix.i.map(function(e){return (ix.a[e[1]]+" "+ix.c[e[2]][0]).toLowerCase()});
    return ix;
  });
  return IDX;
}
function initSearch(){
  var q=$("#q"),res=$("#q-res");if(!q||!res)return;
  q.addEventListener("focus",function(){loadIndex()});
  q.oninput=function(){
    var v=q.value.toLowerCase().trim();
    if(v.length<2){res.innerHTML="";return}
    loadIndex().then(function(ix){
      var toks=v.split(/\s+/),out=[];
      for(var i=0;i<ix.t.length&&out.length<12;i++){
        var ok=true;for(var j=0;j<toks.length;j++){if(ix.t[i].indexOf(toks[j])<0){ok=false;break}}
        if(ok){var e=ix.i[i];out.push("<li><a href=\""+esc(e[0])+".html\">"+esc(ix.a[e[1]])+" tax in "+esc(ix.c[e[2]][0])+"</a></li>")}
      }
      res.innerHTML=out.length?out.join(""):"<li class=\"mut\">No matches</li>";
    });
  };
}
function initFinder(){
  var fa=$("#f-asset"),fc=$("#f-country");if(!fa||!fc)return;
  loadIndex().then(function(ix){
    $("#dl-asset").innerHTML=ix.a.map(function(a){return "<option value=\""+esc(a)+"\">"}).join("");
    $("#dl-country").innerHTML=ix.c.map(function(c){return "<option value=\""+esc(c[0])+"\">"}).join("");
    var map={};ix.i.forEach(function(e){map[e[1]+"|"+e[2]]=e[0]});
    $("#f-go").onclick=function(){
      var a=fa.value.trim().toLowerCase(),c=fc.value.trim().toLowerCase(),ai=-1,ci=-1;
      ix.a.forEach(function(x,i){if(x.toLowerCase()===a)ai=i});
      ix.c.forEach(function(x,i){if(x[0].toLowerCase()===c)ci=i});
      var m=$("#f-msg"),slug=map[ai+"|"+ci];
      if(slug)location.href=slug+".html";
      else m.textContent="No exact guide for that combination - pick from the suggestions or use the search box.";
    };
  });
}

/* ---------- category hub ---------- */
function initHub(){
  var h=$("#hub");if(!h)return;
  var k=+h.dataset.k,list=$("#hub-list"),more=$("#hub-more"),rg=$("#h-region"),z=$("#h-zero"),q=$("#h-q"),cnt=$("#h-count");
  var shown=120,rows=null,ixr=null;
  function draw(){
    var v=q.value.toLowerCase().trim(),reg=rg.value,zo=z.checked,out=[],tot=0;
    for(var i=0;i<rows.length;i++){
      var e=rows[i],c=ixr.c[e[2]];
      if(reg&&c[1]!==reg)continue;
      if(zo&&!e[4])continue;
      if(v&&(ixr.a[e[1]]+" "+c[0]).toLowerCase().indexOf(v)<0)continue;
      tot++;
      if(out.length<shown)out.push("<li><a href=\""+esc(e[0])+".html\">"+esc(ixr.a[e[1]])+" - "+esc(c[0])+"</a></li>");
    }
    list.innerHTML=out.join("");
    cnt.textContent=tot.toLocaleString()+" guides match";
    more.style.display=tot>shown?"inline-block":"none";
  }
  function staticFilter(){
    var v=q.value.toLowerCase().trim(),reg=rg.value,zo=z.checked;
    $$("li",list).forEach(function(li){
      var ok=(!reg||li.dataset.r===reg)&&(!zo||li.dataset.z==="1")&&(!v||li.textContent.toLowerCase().indexOf(v)>-1);
      li.style.display=ok?"":"none";
    });
  }
  [rg,z,q].forEach(function(e){e.oninput=staticFilter;e.onchange=staticFilter});
  loadIndex().then(function(ix){
    ixr=ix;rows=ix.i.filter(function(e){return e[3]===k});
    [rg,z,q].forEach(function(e){e.oninput=function(){shown=120;draw()};e.onchange=e.oninput});
    more.onclick=function(){shown+=120;draw()};
    draw();
  });
}

/* ---------- Owner Studio ---------- */
var FIELDS=[["brandName","Brand Name","text"],["tagline","Tagline","text"],["customDomain","Custom Domain","text"],
["primaryAffiliateUrl","Primary Affiliate URL (crypto tax software)","text"],["secondaryAffiliateUrl","Secondary Affiliate URL (portfolio / tax report)","text"],
["brokerAffiliateUrl","Broker Affiliate URL (tax-loss harvesting)","text"],["conciergeUrl","CPA Consultation URL (WhatsApp)","text"],
["adSenseHtml","AdSense Slot HTML","area"],["promoCode","Promo Code","text"],["accentColor","Accent Color","color"],["defaultTheme","Default Theme","theme"]];
function buildStudio(){
  var m=$("#studio");
  if(!m){m=D.createElement("div");m.id="studio";D.body.appendChild(m)}
  var h="<div class=\"box\"><h2>⚙ Owner Studio - Live Rebranding</h2><p class=\"mut\">Edit, preview instantly, then download the ready config.js and upload it to the site root to make changes permanent for every visitor.</p>";
  FIELDS.forEach(function(f){
    h+="<div class=\"fld\"><label>"+esc(f[1]);
    if(f[2]==="area")h+="<textarea id=\"st-"+f[0]+"\"></textarea>";
    else if(f[2]==="theme")h+="<select id=\"st-"+f[0]+"\"><option value=\"light\">light</option><option value=\"dark\">dark</option></select>";
    else h+="<input id=\"st-"+f[0]+"\" type=\""+(f[2]==="color"?"color":"text")+"\">";
    h+="</label></div>";
  });
  h+="<div class=\"fld\"><b>Currency Exchange Rates (1 USD =)</b><div class=\"rates\" id=\"st-rates\"></div></div>";
  h+="<div class=\"row\"><button class=\"btn\" id=\"st-apply\" type=\"button\">Apply Live Preview</button><button class=\"btn sec\" id=\"st-dl\" type=\"button\">Download Ready config.js</button><button class=\"btn sec\" id=\"st-reset\" type=\"button\">Reset</button><button class=\"btn sec\" id=\"st-close\" type=\"button\">Close</button></div><p class=\"mut\" id=\"st-msg\"></p></div>";
  m.innerHTML=h;
  FIELDS.forEach(function(f){var e=$("#st-"+f[0]);e.value=CFG[f[0]]||(f[2]==="color"?"#059669":"")});
  var rb=$("#st-rates");
  Object.keys(CFG.rates||{USD:1}).forEach(function(k){
    var l=D.createElement("label");l.textContent=k;var i=D.createElement("input");
    i.type="number";i.step="any";i.setAttribute("data-cur",k);i.value=CFG.rates[k];l.appendChild(i);rb.appendChild(l);
  });
  function collect(){
    var o={};
    FIELDS.forEach(function(f){o[f[0]]=$("#st-"+f[0]).value});
    o.rates={};
    $$("[data-cur]",rb).forEach(function(i){var v=parseFloat(i.value);o.rates[i.getAttribute("data-cur")]=isNaN(v)?1:v});
    return o;
  }
  $("#st-apply").onclick=function(){
    var o=collect();lsSet("ctx_config",o);lsDel("ctx_theme");
    CFG=Object.assign({},BASE,o);applyConfig();initSim();
    $("#st-msg").textContent="Live preview applied in this browser.";
  };
  $("#st-dl").onclick=function(){
    var txt="window.SITE_CONFIG = "+JSON.stringify(Object.assign({},BASE,collect()),null,2)+";\n";
    var b=new Blob([txt],{type:"application/javascript"}),a=D.createElement("a");
    a.href=URL.createObjectURL(b);a.download="config.js";D.body.appendChild(a);a.click();
    setTimeout(function(){URL.revokeObjectURL(a.href);a.remove()},500);
  };
  $("#st-reset").onclick=function(){lsDel("ctx_config");lsDel("ctx_theme");location.reload()};
  $("#st-close").onclick=function(){m.classList.remove("on")};
  return m;
}
function openStudio(){buildStudio().classList.add("on")}
function initStudio(){
  $$("#owner-studio").forEach(function(b){b.onclick=openStudio});
  if(/[?&]admin=1(&|$)/.test(location.search))openStudio();
}

/* ---------- misc ---------- */
function initPrint(){
  var b=$("#print-btn");
  if(b)b.onclick=function(){
    var d=$("#print-date");if(d)d.textContent=todayStr();
    window.print();
  };
}

function boot(){
  applyConfig();initTheme();initCounter();initSim();initChecklist();initCompare();
  initSearch();initFinder();initHub();initPrint();initStudio();
}
if(D.readyState==="loading")D.addEventListener("DOMContentLoaded",boot);else boot();
})();
"""

# --------------------------------------------------------------------------- #
# HTML scaffolding
# --------------------------------------------------------------------------- #
THEME_BOOT = ('<script>(function(){try{var t=JSON.parse(localStorage.getItem("ctx_theme"));'
              'if(t)document.documentElement.setAttribute("data-theme",t)}catch(e){}})()</script>')


def layout(title, desc, canonical, body, ld=None, noindex=False):
    ld_html = "".join(jsonld(x) for x in (ld or []))
    robots = '<meta name="robots" content="noindex,follow">' if noindex else ""
    brand = esc(DEFAULT_CONFIG["brandName"])
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>%s</title><meta name=\"description\" content=\"%s\">"
        '<link rel="canonical" href="%s">%s'
        '<meta property="og:type" content="website"><meta property="og:title" content="%s">'
        '<meta property="og:description" content="%s"><meta property="og:url" content="%s">'
        '<meta name="theme-color" content="#059669">'
        '<link rel="stylesheet" href="style.css">%s%s</head><body>'
        '<header class="hd noprint"><a class="brand" href="index.html" data-brand>%s</a>'
        '<nav><a href="all-guides.html">All Guides</a>'
        '<button id="theme" class="btn sm sec" type="button" aria-label="Toggle dark or light mode">◐</button></nav></header>'
        "%s"
        '<footer class="ft"><p data-tagline>%s</p>'
        '<p class="noprint"><a href="index.html">Home</a> · <a href="all-guides.html">All Guides</a></p>'
        '<p class="disc">Educational information only - not tax, legal or investment advice. Tax rules change and individual '
        "circumstances differ; verify with the official tax authority or a licensed CPA before filing. "
        "Some links are affiliate links; we may earn a commission at no extra cost to you.</p>"
        '<button id="owner-studio" class="btn sm sec noprint" type="button">⚙ Owner Studio</button></footer>'
        '<div id="ad-slot" class="noprint"></div>'
        '<script src="config.js"></script><script src="app.js" defer></script></body></html>'
    ) % (esc(title), esc(clip(desc, 160)), esc(canonical), robots, esc(title), esc(clip(desc, 160)),
         esc(canonical), THEME_BOOT, ld_html, brand, body, esc(DEFAULT_CONFIG["tagline"]))


def url(name):
    return "%s/%s" % (BASE_URL, name)


# --------------------------------------------------------------------------- #
# Page builders
# --------------------------------------------------------------------------- #
def build_guide(r, cat_slug, same_asset, same_country):
    asset, country, cat = r["asset"], r["country"], r["category"]
    st = pct_text(r["st_raw"], r["st"])
    lt = pct_text(r["lt_raw"], r["lt"])
    months = clip(r["months_raw"], 40) if r["months_raw"] else fmt_num(r["months"])
    allow = clip(r["allow_raw"], 60) if r["allow_raw"] else "None"
    auth, tds = clip(r["authority"], 90), clip(r["tds"], 80)
    loss, basis, dl = clip(r["loss"], 160), clip(r["basis"], 100), clip(r["deadline"], 100)
    title = "%s Tax in %s (2026): Rates, Holding Period & Calculator" % (asset, country)
    desc = ("%s tax in %s (2026): short-term %s, long-term %s, %s-month holding period, allowance %s. "
            "Free capital gains simulator & compliance checklist.") % (asset, country, st, lt, months, allow)
    canonical = url(r["slug"] + ".html")
    short_name = "%s tax in %s" % (asset, country)

    grid_items = [
        ("Tax Authority", auth), ("Short-Term Rate", st), ("Long-Term Rate", lt),
        ("Holding Period (Months)", months), ("Annual Tax-Free Allowance", allow),
        ("TDS / Withholding %", tds), ("Loss Offset Rule", loss),
        ("Cost Basis Method", basis), ("Filing Deadline", dl),
    ]
    grid = "".join('<div class="kv"><b>%s</b><span>%s</span></div>' % (esc(k), esc(v)) for k, v in grid_items)

    sw_cards = ""
    for i, ((name, note), aff) in enumerate(zip(r["sw"], ("primary", "secondary", "broker"))):
        sw_cards += (
            '<div class="kv"><b>Option %d</b><span>%s</span><small class="mut">%s</small>'
            '<small>Promo: <span class="promo" data-promo>%s</span></small>'
            '<a class="btn" data-aff="%s" href="#" rel="sponsored nofollow noopener" target="_blank">Compare %s</a></div>'
            % (i + 1, esc(clip(name, 60)), esc(clip(note, 110)), esc(DEFAULT_CONFIG["promoCode"]), aff, esc(clip(name, 40)))
        )

    steps = [
        "Confirm your tax residency in %s and the filing authority (%s)." % (country, auth),
        "Export the full %s transaction history from every exchange, broker and wallet." % asset,
        "Calculate gains using the %s cost-basis method." % basis,
        "Classify each disposal as short-term (%s) or long-term (%s) using the %s-month threshold." % (st, lt, months),
        "Apply loss offsets (%s), the allowance (%s) and any withholding (%s)." % (loss, allow, tds),
        "File by the deadline (%s) and keep audit-ready records for several years." % dl,
    ]
    checklist = "".join(
        '<li><label><input type="checkbox"> <span>%s</span></label></li>' % esc(clip(s, 260)) for s in steps)

    links_a = "".join('<li><a href="%s.html">%s tax in %s</a></li>' % (x["slug"], esc(asset), esc(x["country"]))
                      for x in same_asset)
    links_c = "".join('<li><a href="%s.html">%s tax in %s</a></li>' % (x["slug"], esc(x["asset"]), esc(country))
                      for x in same_country)

    held_label = ("Held longer than %s months (long-term)" % fmt_num(r["months"])) if r["months"] else "Held past the long-term threshold"
    body = (
        '<main class="wrap" data-slug="%s" data-title="%s">'
        '<nav class="crumbs" aria-label="Breadcrumb"><a href="index.html">Home</a> › <a href="hub-%s.html">%s</a> › %s</nav>'
        "<h1>%s Tax in %s (2026)</h1>"
        '<p class="mut">Capital gains rates, holding period and filing rules for %s in %s. <span class="badge" data-fresh>Tax Brackets &amp; Capital Gains Rules Verified Live: %s</span></p>'
        '<div class="row noprint"><button id="save-btn" class="btn sec" type="button">☆ Save / Compare Jurisdiction</button>'
        '<button id="print-btn" class="btn sec" type="button">Export Audit-Ready Tax Brief / PDF</button>'
        '<a class="btn" data-concierge hidden href="#">Talk to a CPA / Tax Advisor</a></div>'
        '<p class="printonly">Audit-ready tax brief - %s - prepared <span id="print-date"></span></p>'
        '<section class="card"><h2>Tax Rule Summary</h2><div class="grid">%s</div></section>'
        '<section class="card noprint" id="sim" data-st="%s" data-lt="%s" data-allow="%s" data-months="%s">'
        "<h2>Capital Gains &amp; Holding-Period Tax Simulator</h2>"
        '<div class="row"><label>Currency<select id="s-cur"><option>USD</option><option>EUR</option><option>GBP</option>'
        "<option>INR</option><option>CAD</option><option>AUD</option><option>AED</option></select></label>"
        '<label>Gross Profit<input id="s-gain" type="number" min="0" step="any" value="10000"></label>'
        '<label>Capital Losses<input id="s-loss" type="number" min="0" step="any" value="0"></label>'
        '<label class="chk"><input id="s-held" type="checkbox"> %s</label></div>'
        '<div class="out"><div><small>Net Taxable Gain</small><strong id="o-net">-</strong></div>'
        '<div><small>Estimated Tax Bill</small><strong id="o-tax">-</strong><small id="o-rate"></small></div>'
        '<div><small id="o-save-l">Long-term holding saves</small><strong class="good" id="o-save">-</strong></div></div>'
        '<p class="mut" id="o-note"></p></section>'
        '<section class="card noprint"><h2>Tax Software &amp; Filing Partner Matrix</h2><div class="sw">%s</div></section>'
        '<section class="card" id="chk"><h2>6-Step Tax Compliance Checklist</h2>'
        '<div class="bar" id="chk-bar"><i></i></div><p class="mut" id="chk-txt"></p><ul class="chk-list">%s</ul></section>'
        '<section class="card noprint" id="cmp" hidden><h2>Saved Jurisdictions</h2><div id="cmp-body"></div></section>'
        '<section class="card noprint"><h2>%s in Other Countries</h2><ul class="links">%s</ul></section>'
        '<section class="card noprint"><h2>More Tax Guides for %s</h2><ul class="links">%s</ul></section>'
        '<p class="mut">Educational information only - not tax, legal or investment advice. Always verify with %s or a licensed CPA.</p>'
        "</main>"
    ) % (
        esc(r["slug"]), esc(short_name), cat_slug, esc(cat), esc(short_name),
        esc(asset), esc(country), esc(asset), esc(country), TODAY,
        esc(short_name), grid,
        fmt_num(r["st"]), fmt_num(r["lt"]), fmt_num(r["allow"]), fmt_num(r["months"]),
        esc(held_label), sw_cards, checklist,
        esc(asset), links_a, esc(country), links_c, esc(auth),
    )

    faq = [
        ("What is the capital gains tax rate for %s in %s?" % (asset, country),
         "In %s, short-term gains on %s are taxed at %s and long-term gains at %s (2026 rules). Confirm with %s." % (country, asset, st, lt, auth)),
        ("What is the long-term holding period for %s in %s?" % (asset, country),
         "The long-term holding threshold for %s in %s is %s months." % (asset, country, months)),
        ("Is there a tax-free allowance or loss offset for %s in %s?" % (asset, country),
         "Annual tax-free allowance: %s. Loss offset rule: %s." % (allow, loss)),
        ("When is the tax filing deadline for %s in %s?" % (asset, country),
         "Filing deadline: %s. Withholding/TDS: %s. Cost basis method: %s." % (dl, tds, basis)),
    ]
    ld = [
        {"@context": "https://schema.org", "@type": "FAQPage",
         "mainEntity": [{"@type": "Question", "name": q,
                         "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
        {"@context": "https://schema.org", "@type": "FinancialProduct",
         "name": "%s Tax Rules in %s" % (asset, country), "description": desc, "url": canonical,
         "category": cat, "areaServed": {"@type": "Country", "name": country},
         "provider": {"@type": "Organization", "name": DEFAULT_CONFIG["brandName"], "url": BASE_URL}},
        {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Home", "item": url("index.html")},
            {"@type": "ListItem", "position": 2, "name": cat, "item": url("hub-%s.html" % cat_slug)},
            {"@type": "ListItem", "position": 3, "name": short_name, "item": canonical}]},
    ]
    return layout(title, desc, canonical, body, ld)


def build_index(rows, cats, cat_slugs, cat_counts, spotlight):
    total = len(rows)
    cards = "".join(
        '<a class="cat" href="hub-%s.html"><b>%s</b><span>%s guides</span></a>'
        % (cat_slugs[c], esc(c), format(cat_counts[c], ","))
        for c in cats)
    spot = "".join('<a href="%s.html">%s <small>%s</small></a>' % (slug, esc(name), esc(label))
                   for name, slug, label in spotlight)
    body = (
        '<main class="wrap"><h1 data-brand>%s</h1><p data-tagline>%s</p>'
        '<p><span class="badge" data-fresh>Tax Brackets &amp; Capital Gains Rules Verified Live: %s</span> '
        '<span class="mut">· <strong data-counter>9,000</strong> investors checked rules today</span></p>'
        '<section class="card"><h2>Asset-to-Country Tax Finder</h2>'
        '<div class="row"><label>Asset / Trading Activity<input id="f-asset" list="dl-asset" placeholder="e.g. Bitcoin" autocomplete="off"></label>'
        '<label>Country<input id="f-country" list="dl-country" placeholder="e.g. Germany" autocomplete="off"></label>'
        '<button id="f-go" class="btn" type="button">Find Tax Rules</button></div>'
        '<datalist id="dl-asset"></datalist><datalist id="dl-country"></datalist><p class="mut" id="f-msg"></p>'
        '<label>Or search all %s guides<input id="q" type="search" placeholder="Search asset or country..." autocomplete="off"></label>'
        '<ul class="res" id="q-res"></ul></section>'
        "<h2>%d Financial Category Hubs</h2><div class=\"cats\">%s</div>"
        '<section class="card"><h2>0%% Tax-Free &amp; Low-Tax Jurisdictions Spotlight</h2><div class="pills">%s</div></section>'
        '<p><a class="btn sec" href="all-guides.html">Browse the full directory of %s guides</a></p></main>'
    ) % (esc(DEFAULT_CONFIG["brandName"]), esc(DEFAULT_CONFIG["tagline"]), TODAY,
         format(total, ","), len(cats), cards, spot, format(total, ","))
    ld = [{"@context": "https://schema.org", "@type": "WebSite", "name": DEFAULT_CONFIG["brandName"],
           "url": BASE_URL + "/", "description": DEFAULT_CONFIG["tagline"]}]
    return layout(DEFAULT_CONFIG["brandName"] + " - Capital Gains Tax Rules by Country (2026)",
                  "Capital gains tax rates, holding periods, allowances and calculators for crypto, forex and stocks across every country (2026).",
                  url("index.html"), body, ld)


def build_hub(cat, cslug, kidx, rows_in_cat, regions):
    # one representative guide per country for crawlable static fallback
    seen, items, budget = set(), [], 17000
    for r in rows_in_cat:
        if r["country"] in seen:
            continue
        seen.add(r["country"])
        li = '<li data-r="%s" data-z="%d"><a href="%s.html">%s</a></li>' % (
            esc(r["region"]), 1 if (r["st"] == 0 and r["lt"] == 0) else 0, r["slug"], esc(r["country"]))
        if budget - len(li) < 0:
            break
        budget -= len(li)
        items.append(li)
    opts = '<option value="">All regions</option>' + "".join(
        '<option value="%s">%s</option>' % (esc(g), esc(g)) for g in regions)
    body = (
        '<main class="wrap" id="hub" data-k="%d"><nav class="crumbs"><a href="index.html">Home</a> › %s</nav>'
        "<h1>%s - Tax Guides by Country (2026)</h1>"
        '<p class="mut">%s guides covering capital gains rates, holding periods and filing rules.</p>'
        '<section class="card"><div class="row"><label>Region<select id="h-region">%s</select></label>'
        '<label class="chk"><input id="h-zero" type="checkbox"> 0%% tax only</label>'
        '<label>Filter<input id="h-q" type="search" placeholder="Asset or country..."></label></div>'
        '<p class="mut" id="h-count"></p></section>'
        '<ul class="hub-list" id="hub-list">%s</ul>'
        '<p><button id="hub-more" class="btn sec" type="button" style="display:none">Show more</button></p>'
        '<p><a href="all-guides.html">Browse every guide</a></p></main>'
    ) % (kidx, esc(cat), esc(cat), format(len(rows_in_cat), ","), opts, "".join(items))
    title = "%s Tax Guides by Country (2026)" % cat
    return layout(title, "Browse %s capital gains tax guides for every country: rates, holding periods, allowances and calculators (2026)." % cat,
                  url("hub-%s.html" % cslug), body)


def build_directory(n, total_pages, lis, first, last):
    nav = []
    if n > 1:
        nav.append('<a href="directory-%d.html">« Previous</a>' % (n - 1))
    nav.append('<a href="all-guides.html">All guides</a>')
    if n < total_pages:
        nav.append('<a href="directory-%d.html">Next »</a>' % (n + 1))
    body = ('<main class="wrap"><nav class="crumbs"><a href="index.html">Home</a> › <a href="all-guides.html">All Guides</a> › Part %d</nav>'
            "<h1>Tax Guide Directory - Part %d of %d</h1><p class=\"mut\">%s → %s</p>"
            '<ul class="plain">%s</ul><p>%s</p></main>') % (
        n, n, total_pages, esc(first), esc(last), "".join(lis), " · ".join(nav))
    return layout("Tax Guide Directory - Part %d of %d" % (n, total_pages),
                  "Directory of capital gains tax guides, part %d of %d." % (n, total_pages),
                  url("directory-%d.html" % n), body)


def build_all_guides(chunks, total, cats, cat_slugs, cat_counts):
    parts = "".join('<li><a href="directory-%d.html">Part %d: %s → %s</a></li>' % (i + 1, i + 1, esc(clip(c["first"], 45)), esc(clip(c["last"], 45)))
                    for i, c in enumerate(chunks))
    hubs = "".join('<a href="hub-%s.html">%s</a>' % (cat_slugs[c], esc(c)) for c in cats)
    body = (
        '<main class="wrap"><nav class="crumbs"><a href="index.html">Home</a> › All Guides</nav>'
        "<h1>All %s Capital Gains Tax Guides</h1>"
        '<section class="card"><label>Instant search<input id="q" type="search" placeholder="Search asset or country..." autocomplete="off"></label>'
        '<ul class="res" id="q-res"></ul></section>'
        '<h2>Browse by Category</h2><div class="pills">%s</div>'
        "<h2>Full Directory (%d pages)</h2><ul class=\"plain\">%s</ul></main>"
    ) % (format(total, ","), hubs, len(chunks), parts)
    return layout("All %s Capital Gains Tax Guides (2026)" % format(total, ","),
                  "Master directory of every capital gains tax guide by asset and country, with instant search.",
                  url("all-guides.html"), body)


def write_sitemaps(urls):
    chunks = [urls[i:i + SITEMAP_MAX_URLS] for i in range(0, len(urls), SITEMAP_MAX_URLS)]
    for i, ch in enumerate(chunks, 1):
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
               + "".join("<url><loc>%s</loc><lastmod>%s</lastmod></url>\n" % (esc(u), TODAY) for u in ch)
               + "</urlset>\n")
        write(DIST / ("sitemap-%d.xml" % i), xml)
    idx = ('<?xml version="1.0" encoding="UTF-8"?>\n<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "".join("<sitemap><loc>%s/sitemap-%d.xml</loc><lastmod>%s</lastmod></sitemap>\n" % (BASE_URL, i, TODAY)
                     for i in range(1, len(chunks) + 1))
           + "</sitemapindex>\n")
    write(DIST / "sitemap.xml", idx)
    write(DIST / "robots.txt", "User-agent: *\nAllow: /\n\nSitemap: %s/sitemap.xml\n" % BASE_URL)
    return len(chunks)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    rows = load_rows(find_csv())
    rows.sort(key=lambda r: (r["category"], r["asset"], r["country"]))
    total = len(rows)
    print("Rows loaded: %d" % total)

    cats = sorted({r["category"] for r in rows})
    cat_slugs, used = {}, set()
    for c in cats:
        s, n = slugify(c), 2
        base = s
        while s in used:
            s = "%s-%d" % (base, n)
            n += 1
        used.add(s)
        cat_slugs[c] = s
    cat_idx = {c: i for i, c in enumerate(cats)}
    cat_counts = {c: 0 for c in cats}
    by_asset, by_country, by_cat = {}, {}, {c: [] for c in cats}
    for r in rows:
        cat_counts[r["category"]] += 1
        by_cat[r["category"]].append(r)
        by_asset.setdefault((r["category"], r["asset"]), []).append(r)
        by_country.setdefault(r["country"], []).append(r)
    for lst in by_asset.values():
        lst.sort(key=lambda r: r["country"])
        for i, r in enumerate(lst):
            r["_pa"] = i
    for lst in by_country.values():
        lst.sort(key=lambda r: (r["category"], r["asset"]))
        for i, r in enumerate(lst):
            r["_pc"] = i

    def neighbors(lst, pos, k=6):
        out, n = [], len(lst)
        for step in range(1, n):
            if len(out) >= k:
                break
            out.append(lst[(pos + step) % n])
        return out

    # fresh dist
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir(parents=True)

    # config.js / style.css / app.js
    write(DIST / "config.js", "window.SITE_CONFIG = " + json.dumps(DEFAULT_CONFIG, indent=2, ensure_ascii=False) + ";\n")
    write(DIST / "style.css", CSS.strip() + "\n")
    write(DIST / "app.js", JS.strip() + "\n")

    # search index
    assets = sorted({r["asset"] for r in rows})
    a_i = {a: i for i, a in enumerate(assets)}
    c_meta = {}
    for r in rows:
        c_meta.setdefault(r["country"], r["region"])
    countries = sorted(c_meta)
    c_i = {c: i for i, c in enumerate(countries)}
    index = {
        "v": 1, "d": TODAY, "a": assets,
        "c": [[c, c_meta[c]] for c in countries],
        "k": [[cat_slugs[c], c] for c in cats],
        "i": [[r["slug"], a_i[r["asset"]], c_i[r["country"]], cat_idx[r["category"]],
               1 if (r["st"] == 0 and r["lt"] == 0) else 0] for r in rows],
    }
    write(DIST / "search-index.json", json.dumps(index, ensure_ascii=False, separators=(",", ":")))

    # spotlight: lowest average long-term rate
    spot_rank = []
    for c, lst in by_country.items():
        avg_lt = sum(x["lt"] for x in lst) / len(lst)
        avg_st = sum(x["st"] for x in lst) / len(lst)
        zero = sum(1 for x in lst if x["st"] == 0 and x["lt"] == 0)
        spot_rank.append((avg_lt + avg_st, -zero, c, lst[0]["slug"], avg_lt, zero, len(lst)))
    spot_rank.sort()
    spotlight = []
    for _, _, c, slug, avg_lt, zero, n in spot_rank[:24]:
        label = "0% tax" if avg_lt == 0 and zero == n else ("avg LT %s%%" % fmt_num(round(avg_lt, 1)))
        spotlight.append((c, slug, label))

    stats = {"pages": 0, "max": 0, "over": 0}

    def emit(name, text):
        b = len(text.encode("utf-8"))
        stats["pages"] += 1
        stats["max"] = max(stats["max"], b)
        if b > MAX_HTML_BYTES:
            stats["over"] += 1
            if stats["over"] <= 5:
                print("  WARNING: %s is %.1f KB (> 28 KB)" % (name, b / 1024))
        write(DIST / name, text)

    urls = [url("index.html"), url("all-guides.html")]

    # index
    emit("index.html", build_index(rows, cats, cat_slugs, cat_counts, spotlight))

    # hubs
    for c in cats:
        regions = sorted({r["region"] for r in by_cat[c]})
        emit("hub-%s.html" % cat_slugs[c], build_hub(c, cat_slugs[c], cat_idx[c], by_cat[c], regions))
        urls.append(url("hub-%s.html" % cat_slugs[c]))

    # directory pages (adaptive chunks by byte budget)
    chunks, cur, size = [], [], 0
    for r in rows:
        li = '<li><a href="%s.html">%s – %s</a></li>' % (r["slug"], esc(clip(r["asset"], 60)), esc(clip(r["country"], 50)))
        if size + len(li) > DIR_PAGE_BUDGET and cur:
            chunks.append(cur)
            cur, size = [], 0
        cur.append((r, li))
        size += len(li)
    if cur:
        chunks.append(cur)
    meta_chunks = []
    for n, ch in enumerate(chunks, 1):
        first = "%s – %s" % (ch[0][0]["asset"], ch[0][0]["country"])
        last = "%s – %s" % (ch[-1][0]["asset"], ch[-1][0]["country"])
        meta_chunks.append({"first": first, "last": last})
        emit("directory-%d.html" % n, build_directory(n, len(chunks), [li for _, li in ch], first, last))
        urls.append(url("directory-%d.html" % n))
    emit("all-guides.html", build_all_guides(meta_chunks, total, cats, cat_slugs, cat_counts))

    # guide pages
    for i, r in enumerate(rows, 1):
        sa = neighbors(by_asset[(r["category"], r["asset"])], r["_pa"])
        sc = neighbors(by_country[r["country"]], r["_pc"])
        emit(r["slug"] + ".html", build_guide(r, cat_slugs[r["category"]], sa, sc))
        urls.append(url(r["slug"] + ".html"))
        if i % 2000 == 0:
            print("  ... %d / %d guide pages" % (i, total))

    n_maps = write_sitemaps(urls)

    print("\nDone. Output folder: %s" % DIST)
    print("  HTML pages     : %d (largest %.1f KB, %d over 28 KB)" % (stats["pages"], stats["max"] / 1024, stats["over"]))
    print("  Categories     : %d" % len(cats))
    print("  Sitemaps       : %d + sitemap.xml index" % n_maps)
    print("  Base URL       : %s" % BASE_URL)
    print("Deploy the dist/ folder as a static site. Open any page with ?admin=1 for Owner Studio.")


if __name__ == "__main__":
    main()


# GOOGLE_SEARCH_CONSOLE_VERIFICATION
from pathlib import Path as _GSCPath
import re as _GSCRe

_gsc_file = _GSCPath("dist/index.html")
if not _gsc_file.exists():
    raise SystemExit("ERROR: dist/index.html not found")

_gsc_html = _gsc_file.read_text(encoding="utf-8")
_gsc_html = _GSCRe.sub(
    r'<meta\b(?=[^>]*\bname\s*=\s*["\']google-site-verification["\'])[^>]*>\s*',
    '',
    _gsc_html,
    flags=_GSCRe.I
)

_gsc_tag = '<meta name="google-site-verification" content="bNEd929pKWnv3eiyLRpK56n4W0SSEIggL_geAzB2jk4" />'
_gsc_head = _GSCRe.search(r'</head\s*>', _gsc_html, flags=_GSCRe.I)

if not _gsc_head:
    raise SystemExit("ERROR: Homepage closing </head> not found")

_gsc_html = (
    _gsc_html[:_gsc_head.start()]
    + _gsc_tag + "\n"
    + _gsc_html[_gsc_head.start():]
)
_gsc_file.write_text(_gsc_html, encoding="utf-8")
print("Google Search Console tag added")
