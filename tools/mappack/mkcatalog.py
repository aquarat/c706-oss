# SPDX-License-Identifier: GPL-3.0-or-later
"""Make catalog.json, the list of packs the device installs from
(Menu > Maps; format in docs/design/maps.md, "Catalogue"; parsed by
src/c706/maps/catalog.py).

From a folder of built packs, ready for an upload job:

    .venv/bin/python tools/mappack/mkcatalog.py scan packs/ --out upload/ \\
        [--extra .c7n=routing:c706/maps] [--extra .c7p=postcodes:c706/maps] \\
        [--groups groups.json] [--base URL]

Every <id>.c7m in packs/ becomes one entry: id, name, version, bounds and the
attribution and licence come from the pack's own metadata, size and SHA-256
from the file. <id>.c7d beside it becomes the entry's "dem" object, and each
<id><ext> named by --extra an extra file with that kind and target folder on
the device. upload/ gets catalog.json and a copy of each file under the name
the catalogue points at, <id>-<version><ext>, so the folder can be
synchronised to the bucket as it is and a new build never replaces a file an
old catalogue still names: a file that is already there with other content
is refused (a rebuilt pack needs a new version). --link makes hard links
instead of copies (no second 700 MB; then do not rewrite a pack in place).
An upload job sends the pack files first and catalog.json last.

An extra file has the map pack's version, except a postcode file (.c7p,
tools/postcodes/build.py): its data has a release date of its own, so it
keeps its own version, and its name on the host does not change when only
the maps are rebuilt. Its entry also carries the acknowledgement lines and
the licence from the file's metadata (the device reads those from the file).

Entries of a catalogue that exists kept exactly as they are, beside packs
that were built (their files are not at hand, or must not change: the
United Kingdom's postcode file keeps its own version):

    .venv/bin/python tools/mappack/mkcatalog.py scan packs/ --out upload/ \
        --keep live-catalog.json --keep-id gb --extra .c7n=routing:c706/maps

One extra file added to a catalogue that exists, without the other packs at
hand (every other entry, name and hash stays as it is; an installed entry
then shows "Update" and fetches that file alone):

    .venv/bin/python tools/mappack/mkcatalog.py add live-catalog.json packs/gb.c7p \\
        --extra .c7p=postcodes:c706/maps --out upload/

Groups (the headings of the device's list): --groups FILE with
{"groups": [names in display order], "regions": {"<id>": "<group>"}}; without
it, by the country code the id starts with (GROUPS below).

From the per-region entries build.py writes (--entry), as before:

    .venv/bin/python tools/mappack/mkcatalog.py -o catalog.json gb-rutland.json gb-bristol.json

Entries are sorted by id.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ATTRIBUTION = "\u00a9 OpenStreetMap contributors"
LICENCE = "ODbL-1.0"
LICENCE_URL = "https://www.openstreetmap.org/copyright"

# group by the ISO 3166 country code an id starts with ("gb", "es-canarias")
GROUP_ORDER = ("United Kingdom and Ireland", "Europe", "Africa")
_EUROPE = ("ad al at ba be bg by ch cy cz de dk ee es fi fo fr gr hr hu is it li lt lu lv mc "
           "md me mk mt nl no pl pt ro rs se si sk sm ua va xk").split()
GROUPS = {"gb": "United Kingdom and Ireland", "ie": "United Kingdom and Ireland",
          "im": "United Kingdom and Ireland", "za": "Africa"}
for _c in _EUROPE:
    GROUPS[_c] = "Europe"


def make(entries, generated=None, groups=None, base=None):
    d = {
        "catalog": 1,
        "generated": generated or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
        "licence_url": LICENCE_URL,
        "regions": sorted(entries, key=lambda e: e["id"]),
    }
    if groups:
        d["groups"] = list(groups)
    if base:
        d["base"] = base
    return d


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _src():
    for p in (os.path.join(REPO, "src"), os.path.join(REPO, "sim", "hostmods")):
        if p not in sys.path:
            sys.path.insert(0, p)


def group_of(rid, table=None):
    if table and rid in table:
        return table[rid]
    return GROUPS.get(rid.split("-")[0].lower())


def parse_extra(specs):
    """["EXT=KIND:DIR", ...] -> [(ext, kind, dir)]."""
    out = []
    for s in specs or ():
        try:
            ext, rest = s.split("=", 1)
            kind, d = rest.split(":", 1)
        except ValueError:
            raise ValueError("--extra takes EXT=KIND:DIR, e.g. .c7n=routing:c706/maps")
        if not ext.startswith(".") or ext in (".c7m", ".c7d") or not kind or not d:
            raise ValueError("bad --extra %r" % s)
        out.append((ext, kind, d.strip("/")))
    return out


def _postcode_meta(path, rid):
    _src()
    from c706.places.postcodes import read_meta
    h, meta = read_meta(path)
    if os.path.getsize(path) != h.size():
        raise ValueError("%s: the file's length is not its header's" % path)
    if str(meta.get("id")) != rid:
        raise ValueError("%s holds the postcodes of %r, not of %s" % (path, meta.get("id"), rid))
    v = str(meta.get("version") or "")
    if not v:
        raise ValueError("%s has no version in its metadata" % path)
    more = {}
    for k in ("attribution", "licence", "licence_url"):
        if meta.get(k):
            more[k] = meta[k]
    return v, more


# extra files that carry a version and notices of their own: ext -> f(path, id)
EXTRA_META = {".c7p": _postcode_meta}


def extra_entry(rid, version, path, ext, kind, d):
    """The catalogue's object for one extra file of entry rid."""
    _src()
    from c706.maps import catalog
    if not catalog.safe_dir(d):
        raise ValueError("%r is not a folder the device accepts (under c706/)" % d)
    more = {}
    if ext in EXTRA_META:
        version, more = EXTRA_META[ext](path, rid)
    x = {"kind": kind, "dir": d, "name": rid + ext, "version": version,
         "size": os.path.getsize(path), "sha256": sha256_file(path),
         "url": "%s-%s%s" % (rid, version, ext)}
    x.update(more)
    return x


def scan(packs_dir, extra=(), groups_table=None, log=print):
    """Catalogue entries for the packs in packs_dir, and the files to upload:
    ([entry], [(source path, upload name)])."""
    _src()
    from c706.dem import fmt as demfmt
    from c706.dem.pack import DemPack
    from c706.maps.pack import read_meta
    entries = []
    files = []
    seen = {}
    for name in sorted(os.listdir(packs_dir)):
        if not name.endswith(".c7m"):
            continue
        path = os.path.join(packs_dir, name)
        stem = name[:-4]
        h, meta = read_meta(path)
        rid = str(meta.get("id") or stem)
        if rid != stem:
            raise ValueError("%s holds pack id %r: the device installs it as <id>.c7m, "
                             "so the file must be named %s.c7m" % (name, rid, rid))
        if rid in seen:
            raise ValueError("duplicate pack id %s" % rid)
        seen[rid] = True
        version = str(meta.get("version") or "")
        if not version:
            raise ValueError("%s has no version in its metadata" % name)
        b = h.bounds_e7
        e = {"id": rid, "name": str(meta.get("name") or rid), "version": version,
             "format": h.version, "bounds": [round(v / 1e7, 7) for v in b],
             "size": os.path.getsize(path), "sha256": sha256_file(path),
             "url": "%s-%s.c7m" % (rid, version)}
        if meta.get("built"):
            e["built"] = meta["built"]
        lab = meta.get("labels")
        if isinstance(lab, dict) and lab.get("v"):
            e["labels"] = lab["v"]
        for k, dflt in (("attribution", ATTRIBUTION), ("licence", LICENCE)):
            # only when a pack differs from the catalogue's own notice
            if meta.get(k) and meta[k] != dflt:
                e[k] = meta[k]
        g = group_of(rid, groups_table)
        if g:
            e["group"] = g
        files.append((path, e["url"]))
        dem = os.path.join(packs_dir, stem + ".c7d")
        if os.path.exists(dem):
            p = DemPack(dem, 1)
            dv = str(p.meta.get("version") or version)
            e["dem"] = {"format": demfmt.VERSION, "version": dv,
                        "res_arcsec": p.header.lat_step // 100,
                        "size": os.path.getsize(dem), "sha256": sha256_file(dem),
                        "url": "%s-%s.c7d" % (rid, dv)}
            for k in ("attribution", "licence"):
                if p.meta.get(k):
                    e["dem"][k] = p.meta[k]
            p.close()
            files.append((dem, e["dem"]["url"]))
        for ext, kind, d in extra:
            xp = os.path.join(packs_dir, stem + ext)
            if not os.path.exists(xp):
                continue
            x = extra_entry(rid, version, xp, ext, kind, d)
            e.setdefault("files", []).append(x)
            files.append((xp, x["url"]))
        total = e["size"] + e.get("dem", {}).get("size", 0) + sum(
            x["size"] for x in e.get("files", ()))
        log("%-16s %-28s %s  %d file%s, %.1f MB" % (
            rid, e["name"], version, 1 + ("dem" in e) + len(e.get("files", ())),
            "" if total == e["size"] else "s", total / 1048576))
        entries.append(e)
    return entries, files


def group_list(entries, order=None):
    """Group names in display order: `order` first, then the built-in order,
    then the rest by name; only groups that have entries."""
    have = []
    for e in entries:
        g = e.get("group")
        if g and g not in have:
            have.append(g)
    out = []
    for g in list(order or ()) + list(GROUP_ORDER):
        if g in have and g not in out:
            out.append(g)
    for g in sorted(have):
        if g not in out:
            out.append(g)
    return out


def place(files, out_dir, link=False):
    """Copy (or hard-link) each file into out_dir under its upload name."""
    os.makedirs(out_dir, exist_ok=True)
    for src, name in files:
        dst = os.path.join(out_dir, name)
        if os.path.exists(dst):
            if os.path.samefile(src, dst) or (
                    os.path.getsize(src) == os.path.getsize(dst)
                    and sha256_file(src) == sha256_file(dst)):
                continue
            raise ValueError("%s exists with other content: a rebuilt pack needs a new version"
                             % dst)
        if link:
            try:
                os.link(src, dst)
                continue
            except OSError:
                pass
        shutil.copyfile(src, dst + ".tmp")
        os.replace(dst + ".tmp", dst)


def check(doc, base_url="https://maps.example/catalog.json"):
    """The catalogue as the device parses it; raises when it would not."""
    _src()
    from c706.maps import catalog
    cat = catalog.parse(json.dumps(doc), base_url)
    if len(cat.regions) != len(doc["regions"]):
        raise ValueError("the device would leave out %d entries"
                         % (len(doc["regions"]) - len(cat.regions)))
    for r, e in zip(sorted(cat.regions, key=lambda r: r.id), doc["regions"]):
        if len(r.files) != len(e.get("files", ())) or (r.dem is None) != ("dem" not in e):
            raise ValueError("the device would leave out files of %s" % r.id)
    return cat


def write(doc, path):
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(path + ".tmp", path)


def main_scan(argv):
    ap = argparse.ArgumentParser(prog="mkcatalog.py scan")
    ap.add_argument("packs", help="folder of built packs (<id>.c7m, <id>.c7d ...)")
    ap.add_argument("--out", required=True, help="upload folder: catalog.json and the files")
    ap.add_argument("--extra", action="append", default=[], metavar="EXT=KIND:DIR",
                    help="extra file per pack, e.g. .c7n=routing:c706/maps")
    ap.add_argument("--groups", help="JSON: {\"groups\": [...], \"regions\": {id: group}}")
    ap.add_argument("--base", help="\"base\" for the file URLs (when not beside catalog.json)")
    ap.add_argument("--generated", help="timestamp instead of now (reproducible output)")
    ap.add_argument("--no-files", action="store_true", help="write only catalog.json")
    ap.add_argument("--link", action="store_true", help="hard links instead of copies")
    ap.add_argument("--keep", help="a catalogue (the host's) to keep entries of")
    ap.add_argument("--keep-id", action="append", default=[],
                    help="id of an entry of --keep to copy as it is; repeatable")
    a = ap.parse_args(argv)
    table = None
    order = None
    if a.groups:
        with open(a.groups) as f:
            g = json.load(f)
        table = g.get("regions") or {}
        order = g.get("groups") or []
    try:
        entries, files = scan(a.packs, parse_extra(a.extra), table)
        if a.keep_id:
            if not a.keep:
                ap.error("--keep-id needs --keep")
            with open(a.keep) as f:
                kept = dict((e["id"], e) for e in json.load(f).get("regions", ()))
            built = set(e["id"] for e in entries)
            for rid in a.keep_id:
                if rid not in kept:
                    ap.error("no entry %s in %s" % (rid, a.keep))
                if rid in built:
                    ap.error("%s is both built and kept" % rid)
                entries.append(kept[rid])
        if not entries:
            ap.error("no .c7m packs in %s" % a.packs)
        doc = make(entries, a.generated, group_list(entries, order), a.base)
        check(doc)
        if not a.no_files:
            place(files, a.out, a.link)
    except ValueError as e:
        ap.error(str(e))
    os.makedirs(a.out, exist_ok=True)
    write(doc, os.path.join(a.out, "catalog.json"))
    total = sum(os.path.getsize(s) for s, _n in files)
    print("%s: %d entries, %d files, %.1f MB" % (os.path.join(a.out, "catalog.json"),
                                                 len(entries), len(files), total / 1048576))
    return 0


def add_file(doc, path, ext, kind, d, generated=None):
    """A copy of the catalogue `doc` with the extra file at path (named
    <id><ext>) added to its entry <id>, in place of one of the same name.
    Nothing else changes but "generated". -> (doc, upload name)."""
    name = os.path.basename(path)
    if not name.endswith(ext):
        raise ValueError("%s is not a %s file" % (path, ext))
    rid = name[:-len(ext)]
    doc = json.loads(json.dumps(doc))
    for e in doc.get("regions", ()):
        if e.get("id") == rid:
            break
    else:
        raise ValueError("the catalogue has no entry %r" % rid)
    x = extra_entry(rid, str(e["version"]), path, ext, kind, d)
    files = [f for f in e.get("files", ()) if f.get("name") != x["name"]]
    files.append(x)
    e["files"] = files
    doc["generated"] = generated or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return doc, x["url"]


def main_add(argv):
    ap = argparse.ArgumentParser(prog="mkcatalog.py add")
    ap.add_argument("catalog", help="the catalogue as it is on the host (catalog.json)")
    ap.add_argument("file", help="the extra file, <id><ext>")
    ap.add_argument("--extra", required=True, metavar="EXT=KIND:DIR",
                    help="what the file is, e.g. .c7p=postcodes:c706/maps")
    ap.add_argument("--out", required=True, help="upload folder: catalog.json and the file")
    ap.add_argument("--generated", help="timestamp instead of now (reproducible output)")
    ap.add_argument("--link", action="store_true", help="a hard link instead of a copy")
    a = ap.parse_args(argv)
    try:
        specs = parse_extra([a.extra])
        ext, kind, d = specs[0]
        with open(a.catalog) as f:
            old = json.load(f)
        doc, name = add_file(old, a.file, ext, kind, d, a.generated)
        check(doc)
        place([(a.file, name)], a.out, a.link)
    except (ValueError, KeyError) as e:
        ap.error(str(e))
    os.makedirs(a.out, exist_ok=True)
    write(doc, os.path.join(a.out, "catalog.json"))
    print("%s: %s added to %s, %d bytes" % (os.path.join(a.out, "catalog.json"), name,
                                           os.path.basename(a.file)[:-len(ext)],
                                           os.path.getsize(a.file)))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "scan":
        return main_scan(argv[1:])
    if argv and argv[0] == "add":
        return main_add(argv[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("entries", nargs="+")
    a = ap.parse_args(argv)
    entries = []
    for p in a.entries:
        with open(p) as f:
            entries.append(json.load(f))
    ids = [e["id"] for e in entries]
    if len(set(ids)) != len(ids):
        ap.error("duplicate region ids")
    with open(a.out, "w") as f:
        json.dump(make(entries), f, indent=1, sort_keys=True)
        f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
