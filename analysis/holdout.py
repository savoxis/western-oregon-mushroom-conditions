"""Held-out test of scoring ideas. Re-scores zones locally from the cached ERA5 weather with the unchanged scorer, one idea at a time.
usage: python holdout.py <workdir> [design|test]
  workdir holds root/{cache,zones_extra.json,permits_extra.json} (cache = the server's arch2_* files), sightings.json
  (site/data/c/sightings.json), series.json (data/series.json) and agar.json (val2_fetch.py, years 2016-2026).
  Keep the workdir outside the repo. Run `design` first; its pre-set picking rule is in the loop at the bottom.
  design: every variant on 2016-2022 only; writes picks.json (best variant per species and idea family)
  test:   only the picks, on 2023-2025 and on 2026
Metrics (finds against days when someone reported other mushrooms near the same zone; every day of the year is in the pool,
a gated or out-of-season day counts as score 0, so lengthening or shortening a season cannot win by changing the denominator):
  season  share of (find day, no-find day) pairs in the same zone and year-group where the find day scored higher (50 = no skill)
  weather the same, but pairs must also be in the same calendar month (so the calendar cannot help)
"""
import copy, json, math, os, pickle, sys
from datetime import date, datetime
import numpy as np

W = os.path.abspath(sys.argv[1])
MODE = sys.argv[2]
REPO = os.environ.get("REPO", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(SHROOMS_ROOT=W + "/root", SHROOMS_SITE_DATA=W + "/root/site", SHROOMS_SKILL=REPO + "/scout")
sys.path.insert(0, REPO + "/builder")
import shrooms_build as b
sc = b.sc

YEARS = list(range(2016, 2027))
DESIGN, TEST, CONFIRM = range(2016, 2023), range(2023, 2026), range(2026, 2027)
SPECIES = ["chanterelle", "morel_natural", "king_spring", "king_fall"]
REG = b.sc.load_registry()
ZONES, _, _ = b.all_zones()
ZONES = [z for z in ZONES if not str(z["id"]).startswith("g_")]
sj = json.load(open(W + "/sightings.json"))
agar = json.load(open(W + "/agar.json"))["rows"]


def doy(y, d):
    return (date.fromisoformat(d) - date(y, 1, 1)).days


# ---------------- features, once
def build_features():
    path = W + "/features.pkl"
    if os.path.exists(path):
        return pickle.load(open(path, "rb"))
    feats, melts = {}, {}
    for z in ZONES:
        for y in YEARS:
            data = b.fetch_year(z, y, net=False)
            if not data:
                continue
            dates = data["daily"]["time"]
            precip, tmin, tmax = (data["daily"][k] for k in ("precipitation_sum", "temperature_2m_min", "temperature_2m_max"))
            ht = data["hourly"]["time"]
            st = b.daily_means(ht, data["hourly"]["soil_temperature_0_to_7cm"])
            sm = b.daily_means(ht, data["hourly"]["soil_moisture_0_to_7cm"])
            soil_t, soil_m = [st.get(d) for d in dates], [sm.get(d) for d in dates]
            aug1 = dates.index("%d-08-01" % y) if "%d-08-01" % y in dates else None
            melt = b.melt_out_for(z, y, melts) if z["elev_ft"] >= 3500 else None
            days = []
            for i, d in enumerate(dates):
                dd = date.fromisoformat(d)
                if dd.year != y:
                    continue
                w = b.features_at(i, dates, precip, tmin, tmax, soil_t, soil_m)
                if melt and 3 <= dd.month <= 7:
                    w["melt_out_date"] = melt
                if dd.month >= 8 and aug1 is not None and i >= aug1:
                    w["archive_data"] = {"daily": {"precipitation_sum": precip[aug1:i + 1], "time": dates[aug1:i + 1]}}
                w["data_timestamp"] = d
                w["p60"] = sum((p or 0) for p in precip[max(0, i - 59):i + 1])
                days.append((dd, w))
            feats[(z["id"], y)] = days
        print("features", z["id"], flush=True)
    pickle.dump(feats, open(path, "wb"))
    return feats


FEATS = build_features()


# ---------------- scoring one variant
def score_variant(sp, patch=None, soil_bias=0.0, wfun=None):
    reg = copy.deepcopy(REG)
    b._REG_CACHE.clear()          # the builder caches the registry per coastal flag; without this a patch is silently ignored
    if patch:
        patch(reg["species"][sp])
    out = {}
    for z in ZONES:
        if sp not in b.zone_species(reg, z):
            continue
        zreg = b.reg_for(reg, z)
        for y in YEARS:
            if (z["id"], y) not in FEATS:
                continue
            arr = np.zeros(366)
            have = np.zeros(366, bool)
            for dd, w in FEATS[(z["id"], y)]:
                i = (dd - date(y, 1, 1)).days
                have[i] = True
                if not b.species_in_window(reg, sp, z, dd.month):
                    continue
                if soil_bias or wfun:
                    w = dict(w)
                    if soil_bias and w["soil_t_7d_mean"] is not None:
                        w["soil_t_7d_mean"] += soil_bias * BIAS[dd.month]
                    if wfun:
                        wfun(w)
                b.FakeDT._now = datetime(y, dd.month, dd.day, 12)
                sc.datetime = b.FakeDT
                r = sc.score_species(zreg, sp, z, dd.month, w)
                arr[i] = 0 if r["label"] == "gated out" else r["score"]
            out[(z["id"], y)] = (arr, have)
    sc.datetime = datetime
    return out


BIAS = {1: 0, 2: 0, 3: 5, 4: 6, 5: 3.5, 6: 2.5, 7: 0, 8: 0, 9: 2, 10: 4, 11: 5, 12: 5}


# ---------------- finds and effort
def near(lat, lon, zs, R=40):
    best = None
    for z in zs:
        h = b.haversine_km(lat, lon, z["lat"], z["lon"])
        if h <= R and (best is None or h < best[0]):
            best = (h, z["id"])
    return best and best[1]


def observations(sp):
    zs = [z for z in ZONES if sp in b.zone_species(REG, z)]
    si = sj["species"].index(sp)
    finds, eff = set(), set()
    for r in sj["rows"]:
        if r[1] == si and int(r[2][:4]) in YEARS:
            k = near(r[3], r[4], zs)
            if k:
                finds.add((k, int(r[2][:4]), doy(int(r[2][:4]), r[2])))
    for d, la, lo, g in agar:
        y = int(d[:4])
        if y in YEARS:
            k = near(la, lo, zs)
            if k:
                eff.add((k, y, doy(y, d)))
    return finds, eff


OBS = {}


def obs(sp):
    if sp not in OBS:
        OBS[sp] = observations(sp)
    return OBS[sp]


def strata(sp, scores, years, by_month):
    """{(zone,year): [(stratum, is_find, score)]} over effort-or-find days that have weather."""
    finds, eff = obs(sp)
    out = {}
    for (z, y, i) in finds | eff:
        if y not in years or (z, y) not in scores or not scores[(z, y)][1][i]:
            continue
        m = date.fromordinal(date(y, 1, 1).toordinal() + i).month if by_month else 0
        out.setdefault((z, y), []).append(((z, m), (z, y, i) in finds, scores[(z, y)][0][i]))
    return out


def concordance(rows):
    s = {}
    for st, f, v in rows:
        s.setdefault(st, ([], []))[0 if f else 1].append(v)
    num = den = 0.0
    for f, n in s.values():
        if not f or not n:
            continue
        n = np.sort(np.array(n))
        lo, hi = np.searchsorted(n, f, "left"), np.searchsorted(n, f, "right")
        num += float((lo + hi).sum()) / 2
        den += len(f) * len(n)
    return 100 * num / den if den else float("nan")


def metrics(sp, scores, years):
    return {k: concordance([r for c in strata(sp, scores, years, bm).values() for r in c]) for k, bm in (("season", False), ("weather", True))}


def diff_ci(sp, base, var, years, bm, n=1000):
    a, c = strata(sp, base, years, bm), strata(sp, var, years, bm)
    keys = sorted(a)
    rng = np.random.default_rng(7)
    ds = []
    for _ in range(n):
        pick = rng.integers(0, len(keys), len(keys))
        ra = [r for p in pick for r in a[keys[p]]]
        rc = [r for p in pick for r in c[keys[p]]]
        d = concordance(rc) - concordance(ra)
        if np.isfinite(d):
            ds.append(d)
    return [round(float(np.percentile(ds, q)), 1) for q in (2.5, 97.5)]


# ---------------- ideas
def setv(*path_val):
    def f(cfg):
        for path, val in path_val:
            d = cfg
            for k in path[:-1]:
                d = d[k]
            d[path[-1]] = val
    return f


def bands(shift_lo, shift_hi):
    def f(cfg):
        cfg["elev_bands_ft"] = {k: [max(0, v[0] + shift_lo), v[1] + shift_hi] for k, v in cfg["elev_bands_ft"].items()}
    return f


def rain60(lo, hi):
    def w(f):
        f["precip_14d"] = f["p60"]
    return dict(patch=setv((("moisture",), {"precip_14d_ramp": [lo, hi], "combine": "solo"})), wfun=w)


def P(*pv):
    return dict(patch=setv(*pv))


BIASV = {"half soil-temp correction": dict(soil_bias=0.5), "full soil-temp correction": dict(soil_bias=1.0)}
IDEAS = {
    "chanterelle": {
        "timing": {
            "opener ramp 0/10/70/100": P((("trigger", "tri"), [0, 10, 70, 100])),
            "opener ramp 5/15/60/90": P((("trigger", "tri"), [5, 15, 60, 90])),
            "opener ramp 20/35/80/110": P((("trigger", "tri"), [20, 35, 80, 110])),
            "inland opens Aug": P((("months_interior",), [8, 9, 10, 11])),
            "coast ends Nov": P((("months_coastal",), [8, 9, 10, 11])),
        },
        "rain history": {
            **{"opener %.2f in" % t: P((("trigger", "opener_rule", "rolling_7d_precip_in"), t)) for t in (0.5, 0.75, 1.5, 2.0)},
            "14-day rain ramp 0.2-1.0": P((("moisture", "precip_14d_ramp"), [0.2, 1.0])),
            "14-day rain ramp 1.0-3.0": P((("moisture", "precip_14d_ramp"), [1.0, 3.0])),
            "30-day rain instead of 14": P((("moisture",), {"precip_30d_ramp": [1.0, 3.0], "combine": "solo"})),
            "60-day rain instead of 14": rain60(2.0, 8.0),
        },
        "soil temperature": {**BIASV, "warmer window 45/50/62/68": P((("soil_temp_tri",), [45, 50, 62, 68])),
                             "cooler window 36/42/54/62": P((("soil_temp_tri",), [36, 42, 54, 62]))},
        "elevation": {"ceiling 5000 ft": P((("elev_bands_ft",), {"all": [0, 5000]})),
                      "ceiling 3000 ft": P((("elev_bands_ft",), {"all": [0, 3000]}))},
    },
    "morel_natural": {
        "timing": {
            "season Mar-Jun": P((("months",), [3, 4, 5, 6])),
            "melt-out window 0/5/21/35": P((("trigger", "tri"), [0, 5, 21, 35])),
            "melt-out window 10/20/40/60": P((("trigger", "tri"), [10, 20, 40, 60])),
        },
        "rain history": {
            "30-day rain ramp 1.5-4": P((("moisture", "precip_30d_ramp"), [1.5, 4.0])),
            "soil moisture only": P((("moisture",), {"soil_moisture_ramp": [0.15, 0.30], "combine": "solo"})),
            "60-day rain": rain60(3.0, 10.0),
        },
        "soil temperature": {**BIASV, "warmer window 45/52/60/66": P((("soil_temp_tri",), [45, 52, 60, 66])),
                             "cooler window 38/44/52/60": P((("soil_temp_tri",), [38, 44, 52, 60]))},
        "elevation": {"bands 500 ft wider": dict(patch=bands(-500, 500)), "bands 1500 ft wider": dict(patch=bands(-1500, 1500)),
                      "bands 1000 ft lower": dict(patch=bands(-1000, -1000))},
    },
    "king_spring": {
        "timing": {
            "season Apr-Jul": P((("months",), [4, 5, 6, 7])),
            "season May-Jun": P((("months",), [5, 6])),
            "melt-out window 5/10/21/40": P((("trigger", "tri"), [5, 10, 21, 40])),
            "melt-out window 15/25/45/70": P((("trigger", "tri"), [15, 25, 45, 70])),
        },
        "rain history": {
            "30-day rain ramp 1.5-4": P((("moisture", "precip_30d_ramp"), [1.5, 4.0])),
            "14-day rain": P((("moisture",), {"precip_14d_ramp": [0.3, 1.5], "combine": "solo"})),
            "60-day rain": rain60(2.0, 8.0),
        },
        "soil temperature": {**BIASV, "warmer window 48/54/64/70": P((("soil_temp_tri",), [48, 54, 64, 70])),
                             "cooler window 40/46/56/62": P((("soil_temp_tri",), [40, 46, 56, 62]))},
        "elevation": {"2500-6500 ft": P((("elev_bands_ft",), {"all": [2500, 6500]})),
                      "3500-7000 ft": P((("elev_bands_ft",), {"all": [3500, 7000]}))},
    },
    "king_fall": {
        "timing": {
            "coast ends Nov": P((("months_coastal",), [9, 10, 11])),
            "opens Aug": P((("months_coastal",), [8, 9, 10, 11, 12]), (("months_interior",), [8, 9, 10])),
            "rain-event window 5/7/18/25": P((("trigger", "tri"), [5, 7, 18, 25])),
            "rain-event window 10/14/28/40": P((("trigger", "tri"), [10, 14, 28, 40])),
        },
        "rain history": {
            "trigger rain 0.5 in": P((("trigger", "event_in"), 0.5)),
            "trigger rain 1.5 in": P((("trigger", "event_in"), 1.5)),
            "30-day rain instead of 14": P((("moisture",), {"precip_30d_ramp": [1.0, 3.0], "combine": "solo"})),
            "60-day rain instead of 14": rain60(2.0, 8.0),
        },
        "soil temperature": {**BIASV, "cold edge 45/50/58/64": P((("soil_temp_tri",), [45, 50, 58, 64])),
                             "warm edge 42/45/62/68": P((("soil_temp_tri",), [42, 45, 62, 68]))},
        "elevation": {"interior 2500-6000": P((("elev_bands_ft",), {"coastal": [0, 1500], "interior": [2500, 6000]})),
                      "coast up to 2500": P((("elev_bands_ft",), {"coastal": [0, 2500], "interior": [3500, 6000]}))},
    },
}

if __name__ == "__main__":
    prod = json.load(open(W + "/series.json"))
    base = {sp: score_variant(sp) for sp in SPECIES}
    # control: the local re-score must reproduce the server's history
    n = bad = 0
    for sp in SPECIES:
        for (z, y), (arr, have) in base[sp].items():
            old = prod.get("%s|%s" % (z, sp), {}).get(str(y))
            for i, v in enumerate(old or []):
                if v is not None:
                    n += 1
                    bad += arr[i] != v
    print("control: %d scored cells, %d differ" % (n, bad))
    for sp in SPECIES:
        f, e = obs(sp)
        print(sp, "find-days by period (design, test, 2026):", [sum(1 for k in f if k[1] in ys) for ys in (DESIGN, TEST, CONFIRM)])
    if MODE == "design":
        picks = {}
        for sp in SPECIES:
            m0 = metrics(sp, base[sp], DESIGN)
            print("\n==", sp, "current: season %.1f weather %.1f" % (m0["season"], m0["weather"]))
            for fam, vs in IDEAS[sp].items():
                best = None
                for name, kw in vs.items():
                    m = metrics(sp, score_variant(sp, **kw), DESIGN)
                    gain = {k: m[k] - m0[k] for k in m}
                    print("  %-17s %-32s season %+5.1f  weather %+5.1f" % (fam, name, gain["season"], gain["weather"]))
                    # rule fixed in advance: at least one measure up 1.0 point, neither down more than 1.0; best by the sum
                    if max(gain.values()) >= 1.0 and min(gain.values()) >= -1.0 and (best is None or sum(gain.values()) > best[1]):
                        best = (name, sum(gain.values()))
                if best:
                    picks.setdefault(sp, {})[fam] = best[0]
        json.dump(picks, open(W + "/picks.json", "w"), indent=1)
        print("picks", picks)
    else:
        picks = json.load(open(W + "/picks.json"))
        res = {}
        for sp in SPECIES:
            print("\n==", sp)
            for label, ys in (("design", DESIGN), ("2023-25", TEST), ("2026", CONFIRM)):
                m = metrics(sp, base[sp], ys)
                print("  current          %-8s season %.1f weather %.1f" % (label, m["season"], m["weather"]))
            for fam, name in picks.get(sp, {}).items():
                var = score_variant(sp, **IDEAS[sp][fam][name])
                for label, ys in (("design", DESIGN), ("2023-25", TEST), ("2026", CONFIRM)):
                    m0, m = metrics(sp, base[sp], ys), metrics(sp, var, ys)
                    ci = {k: diff_ci(sp, base[sp], var, ys, bm) for k, bm in (("season", False), ("weather", True))} if label != "design" else {}
                    print("  %-16s %-30s %-8s season %+.1f %s weather %+.1f %s" % (fam, name, label, m["season"] - m0["season"], ci.get("season", ""),
                                                                               m["weather"] - m0["weather"], ci.get("weather", "")))
