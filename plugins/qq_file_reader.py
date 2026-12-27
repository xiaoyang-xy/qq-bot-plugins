"""QQ 文件读取：解析 QQ 发来的文本、Office、PDF、压缩包等文件内容"""

import html
import io
import json
import os
import re
import tarfile
import zipfile
from xml.etree import ElementTree as ET

TEXT_EXTS = {
    "txt", "md", "markdown", "json", "jsonl", "json5", "csv", "tsv", "log", "xml", "html", "htm",
    "ini", "conf", "config", "yaml", "yml", "toml", "properties", "tex", "bib", "srt", "vtt", "ass",
    "vcf", "ics", "js", "mjs", "cjs", "ts", "jsx", "tsx", "py", "java", "c", "h", "cpp", "hpp",
    "cc", "cxx", "cs", "go", "rs", "rb", "php", "sh", "bash", "zsh", "bat", "ps1", "lua", "pl",
    "swift", "kt", "kts", "scala", "clj", "dart", "r", "m", "sql", "gradle", "dockerfile", "gitignore",
    "env", "map", "proto", "sln", "vcxproj", "po", "mo", "sub", "smi", "lrc", "nfo", "diz", "msg",
}
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "bmp", "webp", "ico", "tif", "tiff", "avif"}
HARD_TEXT_CAP = 400000
SMALL_TEXT_TOTAL = 60000


def _ext(name):
    return os.path.splitext(str(name or ""))[1].lstrip(".").lower()


def _format_bytes(n):
    b = int(n or 0)
    if b < 1024:
        return "%d B" % b
    if b < 1048576:
        return "%.1f KB" % (b / 1024.0)
    if b < 1073741824:
        return "%.2f MB" % (b / 1048576.0)
    return "%.2f GB" % (b / 1073741824.0)


def _html_to_text(s):
    t = re.sub(r"<(script|style)\b[\s\S]*?</\1>", "", str(s or ""), flags=re.I)
    t = re.sub(r"<br\b[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"</(p|div|h[1-6]|li|tr|table|section|article|header|footer|blockquote|pre|ul|ol|dl)>", "\n", t, flags=re.I)
    t = re.sub(r"</(td|th)>", "\t", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t\f\v]+\n", "\n", t)).strip()


def _read_text_bytes(buf):
    if buf[:2] == b"\xff\xfe":
        return {"kind": "文本（UTF-16 LE）", "text": buf[2:].decode("utf-16-le", "replace")}
    if buf[:2] == b"\xfe\xff":
        return {"kind": "文本（UTF-16 BE）", "text": buf[2:].decode("utf-16-be", "replace")}
    b = buf[3:] if buf[:3] == b"\xef\xbb\xbf" else buf
    if b"\x00" in b[:8192]:
        return None
    return {"kind": "文本文件", "text": b.decode("utf-8", "replace")}


def _parse_docx(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    lines = []
    for para in re.split(r"</w:p>", xml):
        s = ""
        for m in re.finditer(r"<w:t\b[^>]*>([\s\S]*?)</w:t>|<w:br\b[^>]*\/?>|<w:tab\b[^>]*\/?>", para):
            if m.group(1) is not None:
                s += html.unescape(m.group(1))
            else:
                s += "\t" if "tab" in m.group(0) else "\n"
        lines.append(s)
    return {"kind": "Word 文档（.docx）", "text": re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()}


def _col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def _parse_xlsx(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            ss = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
            for chunk in re.split(r"</si>", ss):
                shared.append("".join(html.unescape(m.group(1)) for m in re.finditer(r"<t\b[^>]*>([\s\S]*?)</t>", chunk)))
        rel_map = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8", "replace")
            for tag in re.findall(r"<Relationship\b[^>]*>", rels):
                rid = re.search(r'Id="([^"]+)"', tag)
                tgt = re.search(r'Target="([^"]+)"', tag)
                if rid and tgt:
                    rel_map[rid.group(1)] = tgt.group(1)
        wb = z.read("xl/workbook.xml").decode("utf-8", "replace")
        sheets = []
        for tag in re.findall(r"<sheet\b[^>]*\/?>", wb):
            nm = re.search(r'name="([^"]+)"', tag)
            rid = re.search(r'r:id="([^"]+)"', tag)
            sheets.append((html.unescape(nm.group(1)) if nm else "Sheet%d" % (len(sheets) + 1), rid.group(1) if rid else ""))
        out = []
        for i, (name, rid) in enumerate(sheets):
            target = rel_map.get(rid, "worksheets/sheet%d.xml" % (i + 1))
            key = target.lstrip("/") if target.startswith("/") else ("xl/" + target.lstrip("/"))
            if key not in names:
                continue
            sx = z.read(key).decode("utf-8", "replace")
            rows = []
            for chunk in re.split(r"</row>", sx)[:5000]:
                cells = []
                for m in re.finditer(r"<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)", chunk):
                    attrs, body = m.group(1) or "", m.group(2) or ""
                    t = re.search(r't="([^"]+)"', attrs)
                    t = t.group(1) if t else "n"
                    ref = re.search(r'r="([A-Z]+)', attrs)
                    col = _col_index(ref.group(1)) if ref else (len(cells) + 1)
                    value = ""
                    if t == "s":
                        v = re.search(r"<v>([\s\S]*?)</v>", body)
                        value = shared[int(v.group(1))] if v and v.group(1).isdigit() and int(v.group(1)) < len(shared) else ""
                    elif t == "inlineStr":
                        value = "".join(html.unescape(mm.group(1)) for mm in re.finditer(r"<t\b[^>]*>([\s\S]*?)</t>", body))
                    else:
                        v = re.search(r"<v>([\s\S]*?)</v>", body)
                        value = html.unescape(v.group(1)) if v else ""
                    cells.append((col, str(value).replace("\t", " ").replace("\n", " ")))
                if not cells:
                    continue
                max_col = max(c[0] for c in cells)
                arr = [""] * max_col
                for col, val in cells:
                    arr[col - 1] = val
                rows.append("\t".join(arr).rstrip("\t"))
            out.append("# 工作表：%s\n%s" % (name, "\n".join(rows)))
    if not out:
        raise ValueError("xlsx: 未找到工作表")
    return {"kind": "Excel 工作簿（.xlsx）", "text": "\n\n".join(out).strip()}


def _parse_pptx(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        slides = sorted((n for n in z.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)))
        if not slides:
            raise ValueError("pptx: 未找到幻灯片")
        out = []
        for k in slides:
            num = re.search(r"slide(\d+)\.xml", k).group(1)
            xml = z.read(k).decode("utf-8", "replace")
            s = "\n".join(html.unescape(m.group(1)) for m in re.finditer(r"<a:t\b[^>]*>([\s\S]*?)</a:t>", xml))
            out.append("## 第 %s 页\n%s" % (num, s)).strip()
    return {"kind": "演示文稿（.pptx）", "text": "\n\n".join(out).strip()}


def _parse_odt(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        xml = z.read("content.xml").decode("utf-8", "replace")
    text = "\n".join(html.unescape(re.sub(r"<[^>]+>", "", c))
                     for c in re.split(r"</text:(?:p|h)>", xml.replace("<text:tab/>", "\t").replace("<text:line-break/>", "\n")))
    return {"kind": "OpenDocument（.odt）", "text": re.sub(r"\n{3,}", "\n\n", text).strip()}


def _parse_epub(buf):
    with zipfile.ZipFile(io.BytesIO(buf)) as z:
        names = set(z.namelist())
        container = z.read("META-INF/container.xml").decode("utf-8", "replace")
        m = re.search(r'full-path="([^"]+)"', container)
        if not m:
            raise ValueError("epub: 找不到 OPF 包文件")
        opf_path = m.group(1)
        opf = z.read(opf_path).decode("utf-8", "replace")
        opf_dir = os.path.dirname(opf_path)
        manifest = {}
        for tag in re.findall(r"<item\b[^>]*\/?>", opf):
            i = re.search(r'id="([^"]+)"', tag)
            h = re.search(r'href="([^"]+)"', tag)
            if i and h:
                manifest[i.group(1)] = h.group(1)
        spine = [mm.group(1) for tag in re.findall(r"<itemref\b[^>]*\/?>", opf)
                 for mm in [re.search(r'idref="([^"]+)"', tag)] if mm]
        parts = []
        for sid in spine:
            href = manifest.get(sid)
            if not href:
                continue
            key = os.path.normpath(os.path.join(opf_dir, href)).replace("\\", "/")
            if key in names:
                parts.append(_html_to_text(z.read(key).decode("utf-8", "replace")))
    if not parts:
        raise ValueError("epub: 正文为空")
    return {"kind": "EPUB 电子书", "text": "\n\n".join(parts).strip()}


def _parse_rtf(buf):
    s = buf.decode("latin1")
    skip_dest = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "fldinst", "operator",
                 "header", "footer", "footnote", "annotation", "headery", "footery", "themedata",
                 "datastore", "xmlopen", "xmlattr", "xmlname", "rsidtbl", "latents", "listtable",
                 "listoverridetable", "pgptbl", "revtbl", "nextfile", "filetbl"}
    word_map = {"par": "\n", "line": "\n", "row": "\n", "cell": "\t", "tab": "\t",
                "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
                "endash": "–", "emdash": "—", "bullet": "·", "larrow": "←", "rarrow": "→",
                "emspace": " ", "enspace": " ", "qspace": " "}
    frames = [{"skip": False, "first": True}]
    is_skip = lambda: any(f["skip"] for f in frames)
    out = []
    pending = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "{":
            frames.append({"skip": False, "first": True}); i += 1; continue
        if ch == "}":
            if len(frames) > 1:
                frames.pop()
            i += 1; continue
        if ch == "\\":
            c1 = s[i + 1] if i + 1 < len(s) else ""
            if c1 in ("\\", "{", "}"):
                if not is_skip():
                    out.append(c1)
                i += 2; continue
            hx = re.match(r"\\'([0-9a-fA-F]{2})", s[i:])
            if hx:
                if not is_skip():
                    if pending > 0:
                        pending -= 1
                    else:
                        out.append(bytes([int(hx.group(1), 16)]).decode("cp1252", "replace"))
                i += len(hx.group(0)); continue
            mw = re.match(r"\\([a-zA-Z]+)(-?\d+)?[ ]?", s[i:])
            if mw:
                word, arg, top = mw.group(1), mw.group(2), frames[-1]
                if top["first"]:
                    top["first"] = False
                    if word in skip_dest:
                        top["skip"] = True
                if not is_skip():
                    if word == "u" and arg is not None:
                        out.append(chr(int(arg) % 65536))
                        pending = 1
                    elif word in word_map:
                        out.append(word_map[word])
                i += len(mw.group(0)); continue
            i += 1; continue
        if ch == "*" and i > 0 and s[i - 1] == "\\":
            i += 1; continue
        if not is_skip():
            if pending > 0 and ch not in " \r\n":
                pending -= 1
            elif ch != "\r":
                out.append(ch)
        i += 1
    return {"kind": "RTF 文档", "text": re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()}


def _parse_pdf(buf):
    whole = buf.decode("latin1")
    if re.search(r"/Encrypt\s+\d+\s+\d+\s+R", whole):
        raise ValueError("PDF 已加密，无法读取")
    objs = {}
    for mo in re.finditer(r"(\d+)\s+(\d+)\s+obj\b", whole):
        start = mo.end()
        end = whole.find("endobj", start)
        if end < 0:
            break
        body = whole[start:end]
        sm = re.search(r"stream(?:\r\n|\n|\r)", body)
        if sm:
            dict_text = body[:sm.start()]
            s_byte = start + sm.end()
            e_byte = start + body.find("endstream", sm.end())
            if e_byte > s_byte and whole[e_byte - 1] == "\n":
                e_byte -= 1
            if e_byte > s_byte and whole[e_byte - 1] == "\r":
                e_byte -= 1
            objs[(int(mo.group(1)), int(mo.group(2)))] = (dict_text.strip(), buf[s_byte:e_byte])
        else:
            objs[(int(mo.group(1)), int(mo.group(2)))] = (body.strip(), None)
    if not objs:
        raise ValueError("pdf: 找不到间接对象")

    def parse_val(s, i=0):
        while i < len(s) and s[i].isspace():
            i += 1
        if s.startswith("<<", i):
            out = {}
            i += 2
            while True:
                while i < len(s) and s[i].isspace():
                    i += 1
                if s.startswith(">>", i):
                    return out, i + 2
                if i >= len(s) or s[i] != "/":
                    break
                nm = re.match(r"/([^\s<>\[\]()/]+)", s[i:])
                i += len(nm.group(0))
                v, i = parse_val(s, i)
                out[nm.group(1)] = v
            return out, i
        if s.startswith("[", i):
            out = []
            i += 1
            while True:
                while i < len(s) and s[i].isspace():
                    i += 1
                if i >= len(s) or s[i] == "]":
                    return out, i + 1
                v, i = parse_val(s, i)
                out.append(v)
        if s.startswith("/", i):
            nm = re.match(r"/([^\s<>\[\]()/]+)", s[i:])
            return {"$name": nm.group(1)}, i + len(nm.group(0))
        if s.startswith("(", i):
            depth, i, b = 1, i + 1, bytearray()
            while i < len(s) and depth > 0:
                c = s[i]
                if c == "\\":
                    c1 = s[i + 1]
                    mp = {"n": 10, "r": 13, "t": 9, "b": 8, "f": 12, "(": 40, ")": 41, "\\": 92}
                    if c1 in mp:
                        b.append(mp[c1]); i += 2; continue
                    octal = re.match(r"[0-7]{1,3}", s[i + 1:])
                    if octal:
                        b.append(int(octal.group(0), 8)); i += 1 + len(octal.group(0)); continue
                    b.extend(c1.encode("latin1")); i += 2; continue
                if c == "(":
                    depth += 1
                if c == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1; break
                b.extend(c.encode("latin1")); i += 1
            return {"$lit": bytes(b)}, i
        if s.startswith("<", i):
            e = s.find(">", i + 1)
            if e < 0:
                return None, i + 1
            return {"$hex": bytes.fromhex(re.sub(r"\s+", "", s[i + 1:e]))}, e + 1
        num = re.match(r"[+-]?\d*\.?\d+(?:[eE][+-]?\d+)?", s[i:])
        if num:
            i += len(num.group(0))
            j = i
            while j < len(s) and s[j].isspace():
                j += 1
            g = re.match(r"\s+(\d+)\s+R\b", s[i:])
            if g:
                return {"$ref": (int(num.group(0)), int(g.group(1)))}, i + len(g.group(0))
            return float(num.group(0)) if "." in num.group(0) or "e" in num.group(0).lower() else int(num.group(0)), i
        return None, i + 1

    parsed_cache = {}

    def get_dict(key):
        if key not in parsed_cache:
            parsed_cache[key] = parse_val(objs[key][0])[0] if key in objs else {}
        return parsed_cache[key]

    def deref(v, seen=None):
        seen = seen or set()
        if isinstance(v, dict) and "$ref" in v:
            k = v["$ref"]
            if k in seen:
                return None
            return deref(get_dict(k), seen | {k})
        if isinstance(v, dict):
            return {kk: deref(vv, seen) for kk, vv in v.items()}
        if isinstance(v, list):
            return [deref(x, seen) for x in v]
        return v

    def decode_stream(key):
        if key not in objs or objs[key][1] is None:
            return None
        data = objs[key][1]
        d = deref(get_dict(key)) or {}
        filters = d.get("Filter")
        if not filters:
            filters = []
        if not isinstance(filters, list):
            filters = [filters]
        import zlib
        for f in filters:
            name = f.get("$name") if isinstance(f, dict) else None
            if name == "FlateDecode":
                try:
                    data = zlib.decompress(data)
                except Exception:
                    return None
            elif name == "ASCIIHexDecode":
                h = re.sub(r"[^0-9a-fA-F>]", "", data.decode("latin1"))
                h = h.rstrip(">")
                if len(h) % 2:
                    h += "0"
                data = bytes.fromhex(h)
            elif name == "ASCII85Decode":
                s = re.sub(r"\s+", "", data.decode("latin1")).split("~>")[0]
                out = bytearray()
                grp = []
                for ch in s:
                    if ch == "z" and not grp:
                        out.extend(b"\0\0\0\0"); continue
                    c = ord(ch) - 33
                    if 0 <= c <= 84:
                        grp.append(c)
                        if len(grp) == 5:
                            n = 0
                            for x in grp:
                                n = n * 85 + x
                            out.extend(n.to_bytes(4, "big")); grp = []
                if grp:
                    while len(grp) < 5:
                        grp.append(84)
                    n = 0
                    for x in grp:
                        n = n * 85 + x
                    out.extend(n.to_bytes(4, "big")[:len(grp) - 1])
                data = bytes(out)
            else:
                return None
        return data

    catalog = None
    for k in objs:
        d = deref(get_dict(k)) or {}
        if d.get("Type", {}).get("$name") == "Catalog" if isinstance(d.get("Type"), dict) else False:
            catalog = (k, d); break
    if not catalog:
        for k in objs:
            d = deref(get_dict(k)) or {}
            if isinstance(d.get("Type"), dict) and d["Type"].get("$name") == "Catalog":
                catalog = (k, d); break
    if not catalog:
        raise ValueError("pdf: 找不到 Catalog")

    pages = []

    def walk(node, inherited=None, seen=None):
        seen = seen or set()
        n = deref(node) if isinstance(node, dict) and "$ref" in node else node
        if not isinstance(n, dict):
            return
        key = n.get("$ref")
        if key and key in seen:
            return
        t = n.get("Type")
        tname = t.get("$name") if isinstance(t, dict) else None
        res = n if "Resources" in n else (dict(n, Resources=inherited) if inherited else n)
        if tname == "Pages":
            for kid in n.get("Kids") or []:
                walk(kid, res.get("Resources"), seen | ({key} if key else set()))
        elif tname == "Page":
            pages.append((n, res.get("Resources")))

    walk(catalog[1].get("Pages"))

    def decode_utf16_hex(h):
        try:
            return bytes.fromhex(re.sub(r"\s+", "", h)).decode("utf-16-be", "replace")
        except Exception:
            return ""

    def parse_cmap(s):
        m = {}
        for blk in re.findall(r"beginbfchar([\s\S]*?)endbfchar", s):
            for a, b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
                m[int(a, 16)] = decode_utf16_hex(b)
        for blk in re.findall(r"beginbfrange([\s\S]*?)endbfrange", s):
            for a, b, c in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", blk):
                lo, hi = int(a, 16), int(b, 16)
                base = bytearray.fromhex(c)
                for code in range(lo, min(hi, lo + 65536) + 1):
                    bb = bytearray(base)
                    if bb:
                        bb[-1] = (bb[-1] + (code - lo)) & 255
                    m[code] = decode_utf16_hex(bb.hex())
            for a, b, arr in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[([\s\S]*?)\]", blk):
                lo = int(a, 16)
                dsts = re.findall(r"<([0-9A-Fa-f]+)>", arr)
                for idx, dst in enumerate(dsts):
                    m[lo + idx] = decode_utf16_hex(dst)
        return m

    glyph = {"space": " ", "quotesingle": "'", "quoteleft": "‘", "quoteright": "’",
             "quotedblleft": "“", "quotedblright": "”", "bullet": "•", "endash": "–",
             "emdash": "—", "ellipsis": "…", "minus": "−", "fi": "fi", "fl": "fl",
             "euro": "€", "trademark": "™", "degree": "°", "multiply": "×", "divide": "÷"}
    cp1252 = [bytes([b]).decode("cp1252", "replace") if b >= 0x80 else chr(b) for b in range(256)]

    def build_font(font, key):
        f = deref(font) if isinstance(font, dict) else None
        if not isinstance(f, dict):
            return None
        tu = None
        tu_ref = f.get("ToUnicode")
        if isinstance(tu_ref, dict) and "$ref" in tu_ref:
            stream = decode_stream(tu_ref["$ref"])
            if stream:
                tu = parse_cmap(stream.decode("latin1"))
        subtype = f.get("Subtype")
        if isinstance(subtype, dict) and subtype.get("$name") == "Type0":
            return {"cid": True, "tu": tu, "diff": {}, "baseWin": True}
        diff = {}
        enc = deref(f.get("Encoding")) if f.get("Encoding") else None
        base_win = isinstance(enc, dict) and isinstance(enc.get("BaseEncoding"), dict) and enc["BaseEncoding"].get("$name") == "WinAnsiEncoding"
        if isinstance(enc, dict) and "Differences" in enc:
            code = 0
            for item in deref(enc["Differences"]) or []:
                if isinstance(item, (int, float)):
                    code = int(item)
                elif isinstance(item, dict) and "$name" in item:
                    nm = item["$name"]
                    diff[code] = glyph.get(nm, nm if len(nm) == 1 else "")
                    code += 1
        return {"cid": False, "tu": tu, "diff": diff, "baseWin": base_win or enc is None}

    def decode_show(data, fnt):
        out = []
        if fnt["cid"]:
            for i in range(0, len(data) - 1, 2):
                code = data[i] * 256 + data[i + 1]
                ch = (fnt["tu"] or {}).get(code)
                if ch:
                    out.append(ch)
        else:
            for b in data:
                ch = (fnt["tu"] or {}).get(b) or fnt["diff"].get(b)
                if ch is None and fnt["baseWin"]:
                    ch = cp1252[b]
                if ch and ord(ch[0]) >= 32:
                    out.append(ch)
        return "".join(out)

    page_texts = []
    for page, res_node in pages:
        res = deref(res_node) or {}
        fonts = {}
        fd = deref(res.get("Font")) if res.get("Font") else None
        if isinstance(fd, dict):
            for fk, fv in fd.items():
                fnt = build_font(fv, fk)
                if fnt:
                    fonts[str(fk)] = fnt
        contents = page.get("Contents")
        if not contents:
            page_texts.append("")
            continue
        if not isinstance(contents, list):
            contents = [contents]
        content = ""
        for c in contents:
            ref = c.get("$ref") if isinstance(c, dict) else None
            if ref:
                d = decode_stream(ref)
                if d:
                    content += d.decode("latin1", "replace")
        if not content:
            page_texts.append("")
            continue
        out, cur_font, fs, x, y, have_pos, last_x, last_y = [], None, 12, 0, 0, False, 0, 0
        tokens = []
        i = 0
        while i < len(content):
            c = content[i]
            if c.isspace():
                i += 1; continue
            if c == "%":
                while i < len(content) and content[i] != "\n":
                    i += 1
                continue
            if c == "/":
                nm = re.match(r"/([^\s<>\[\]()/]+)", content[i:])
                tokens.append(("name", nm.group(1))); i += len(nm.group(0)); continue
            n = re.match(r"[+-]?\d*\.?\d+", content[i:])
            if n:
                tokens.append(("num", n.group(0))); i += len(n.group(0)); continue
            w = re.match(r"[a-zA-Z']+", content[i:])
            if w:
                tokens.append(("op", w.group(0))); i += len(w.group(0)); continue
            i += 1
        stack = []

        def emit(data):
            nonlocal have_pos, last_x, last_y, out
            if not cur_font:
                return
            s = decode_show(data, cur_font)
            if not s:
                return
            if have_pos:
                if y < last_y - fs * 0.6:
                    out.append("\n")
                elif x > last_x + fs * 0.45:
                    out.append(" ")
            out.append(s); last_x, last_y, have_pos = x, y, True

        for idx, (tt, tv) in enumerate(tokens):
            if tt == "num":
                stack.append(float(tv))
            elif tt == "name":
                stack.append("$" + tv)
            elif tt == "op":
                if tv == "Tf" and len(stack) >= 2:
                    fs = stack[-1] or fs
                    fname = str(stack[-2]).lstrip("$")
                    cur_font = fonts.get(fname, cur_font)
                elif tv == "Tm" and len(stack) >= 6:
                    x, y = stack[-2], stack[-1]
                elif tv in ("Td", "TD") and len(stack) >= 2:
                    x += stack[-2]; y += stack[-1]
                elif tv == "Tj":
                    emit(stack[-1].encode("latin1", "replace")) if isinstance(stack[-1], str) else None
                stack = []
        page_texts.append("".join(out))
    text = "\n\n".join(t.strip() for t in page_texts if t.strip()).strip()
    if not text:
        raise ValueError("PDF 里提取不到文字（可能是扫描件/图片型 PDF，或使用了无法识别的编码）")
    return {"kind": "PDF 文档（%d 页，尽力解析）" % len(pages), "text": text}


def _parse_tar(buf):
    entries = []
    p = 0
    while p + 512 <= len(buf):
        if not any(buf[p + i:p + i + 64].strip(b"\0") for i in range(0, 512, 64)):
            break
        name = buf[p:p + 100].decode("utf-8", "replace").rstrip("\0")
        size = int(buf[p + 124:p + 136].decode("ascii", "replace").strip("\0 ").replace(" ", "0") or "0", 8)
        typ = chr(buf[p + 156] or 48)
        prefix = buf[p + 345:p + 500].decode("utf-8", "replace").rstrip("\0")
        if prefix:
            name = prefix + "/" + name
        data = buf[p + 512:p + 512 + size]
        if typ in ("0", "\0") and name:
            entries.append({"name": name, "size": size, "data": data})
        p += 512 + ((size + 511) // 512) * 512
    return entries


def _archive_text(entries, label):
    rows = ["- %s（%s）" % (e["name"], _format_bytes(e.get("size", len(e.get("data") or b"")))) for e in entries]
    head = "%s，共 %d 项：\n%s" % (label, len(entries), "\n".join(rows))
    budget = SMALL_TEXT_TOTAL
    bodies = []
    for e in entries:
        data = e.get("data")
        if data and _ext(e["name"]) in TEXT_EXTS and len(data) < 200000 and budget > 0:
            t = data.decode("utf-8", "replace")[:budget]
            bodies.append("--- %s ---\n%s" % (e["name"], t))
            budget -= len(t)
    return {"kind": label, "text": head + ("\n\n其中文本文件内容：\n\n" + "\n\n".join(bodies) if bodies else "")}


def _image_info(buf):
    kind, w, h = "图片", 0, 0
    if buf[:8] == b"\x89PNG\r\n\x1a\n" and len(buf) >= 24:
        kind, w, h = "PNG 图片", int.from_bytes(buf[16:20], "big"), int.from_bytes(buf[20:24], "big")
    elif buf[:3] == b"\xff\xd8\xff":
        kind = "JPEG 图片"
        p = 2
        while p + 9 < len(buf):
            if buf[p] == 0xff and buf[p + 1] in (0xc0, 0xc1, 0xc2, 0xc3):
                h = int.from_bytes(buf[p + 5:p + 7], "big"); w = int.from_bytes(buf[p + 7:p + 9], "big"); break
            p += 1
    elif buf[:3] == b"GIF":
        kind, w, h = "GIF 图片", int.from_bytes(buf[6:8], "little"), int.from_bytes(buf[8:10], "little")
    elif buf[:2] == b"BM":
        kind, w, h = "BMP 图片", int.from_bytes(buf[18:22], "little"), int.from_bytes(buf[22:26], "little")
    elif buf[:4] == b"RIFF" and buf[8:12] == b"WEBP":
        kind = "WebP 图片"
    return {"kind": kind, "text": None, "meta": "%s，尺寸 %d × %d" % (kind, w, h), "image": True}


def _sniff_binary(buf, name):
    head = buf[:16]
    if head[:4] == b"\xd0\xcf\x11\xe0":
        return {"kind": "老式 Office 文档", "text": None, "meta": "老式 OLE 复合文档（.doc/.xls/.ppt）：无法直接解析，请用 Office/WPS 另存为 .docx/.xlsx/.pptx 后重发"}
    if head[:4] == b"Rar!":
        return {"kind": "RAR 压缩包", "text": None, "meta": "RAR 压缩包：无法自动解压"}
    if head[:6] == b"\x37\x7a\xbc\xaf\x27\x1c":
        return {"kind": "7z 压缩包", "text": None, "meta": "7z 压缩包：无法自动解压"}
    if head[:15] == b"SQLite format 3":
        return {"kind": "SQLite 数据库", "text": None, "meta": "SQLite 数据库文件（二进制），无法当作文字读取"}
    if head[:4] == b"OggS":
        return {"kind": "OGG 媒体", "text": None, "meta": "Ogg 音频/视频（二进制）"}
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xff and (head[1] & 0xe0) == 0xe0):
        return {"kind": "MP3 音频", "text": None, "meta": "MP3 音频（二进制）"}
    if buf[4:8] == b"ftyp":
        return {"kind": "MP4 媒体", "text": None, "meta": "MP4 视频/音频（二进制）"}
    if head[:2] == b"MZ":
        return {"kind": "Windows 程序", "text": None, "meta": "Windows 可执行程序（二进制）"}
    if head[:2] == b"\x7fE":
        return {"kind": "ELF 程序", "text": None, "meta": "ELF 可执行文件（二进制）"}
    return {"kind": "未知二进制", "text": None, "meta": "二进制文件「%s」，无法提取文字" % name}


def extract_text(data, name=""):
    """把文件字节解析成 {"kind", "text", "meta"}；text 为 None 表示无法读取文字。"""
    ext = _ext(name)
    if zipfile.is_zipfile(io.BytesIO(data)):
        if ext == "docx" or b"word/document.xml" in data[:200000]:
            return _parse_docx(data)
        if ext == "xlsx" or b"xl/workbook.xml" in data[:200000]:
            return _parse_xlsx(data)
        if ext == "pptx" or b"ppt/slides/" in data[:200000]:
            return _parse_pptx(data)
        if ext == "odt":
            return _parse_odt(data)
        if ext == "epub":
            return _parse_epub(data)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            entries = [{"name": i.filename, "size": i.file_size,
                        "data": z.read(i.filename) if i.file_size < 200000 else None}
                       for i in z.infolist() if not i.is_dir()]
        return _archive_text(entries, "ZIP 压缩包")
    if data[:4] == b"%PDF" or ext == "pdf":
        return _parse_pdf(data)
    if ext in ("tar", "gz", "tgz") or data[:2] == b"\x1f\x8b":
        raw = data
        if data[:2] == b"\x1f\x8b":
            import gzip
            raw = gzip.decompress(data)
        return _archive_text(_parse_tar(raw), "tar 归档")
    if ext == "rtf" or data[:5] == b"{\\rtf":
        return _parse_rtf(data)
    if ext in IMAGE_EXTS:
        return _image_info(data)
    txt = _read_text_bytes(data)
    if txt is not None:
        if len(txt["text"]) > HARD_TEXT_CAP:
            txt["text"] = txt["text"][:HARD_TEXT_CAP] + "\n…（内容过长已截断）"
        return txt
    return _sniff_binary(data, name)


def _list_files(args, ctx):
    root = os.environ.get("QQ_RECEIVED_DIR") or os.path.join(os.getcwd(), "qq-received")
    if not os.path.isdir(root):
        return "还没有收到过 QQ 文件。发一个文件给机器人后即可读取。"
    keyword = str(args.get("keyword") or "").strip().lower()
    rows = []
    for dirpath, _, filenames in os.walk(root):
        for fn in sorted(filenames):
            if keyword and keyword not in fn.lower():
                continue
            p = os.path.join(dirpath, fn)
            try:
                sz = _format_bytes(os.path.getsize(p))
            except OSError:
                sz = "?"
            rows.append("- %s（%s）" % (os.path.relpath(p, root), sz))
    if not rows:
        return "没有匹配的文件。"
    return "已收文件（%d 个）：\n%s" % (len(rows), "\n".join(rows[:100]))


async def read_qq_file(ctx):
    args = getattr(ctx, "args", None) or []
    tail = " ".join(str(a) for a in args[1:] if a) if isinstance(args, (list, tuple)) else str(args)
    tail = tail.strip()
    if tail.startswith("list") or tail.startswith("列表"):
        return await ctx.reply(_list_files({}, ctx))
    if not tail:
        return await ctx.reply("用法：/read_file 文件名（或直接说「看看这个文件」）；/read_file list 查看已收文件列表。")
    root = os.environ.get("QQ_RECEIVED_DIR") or os.path.join(os.getcwd(), "qq-received")
    matches = []
    if os.path.isdir(root):
        for dirpath, _, filenames in os.walk(root):
            for fn in filenames:
                if tail.lower() in fn.lower():
                    matches.append(os.path.join(dirpath, fn))
    if not matches:
        return await ctx.reply("在已收文件里没找到「%s」。可先用 /read_file list 查看列表，或请确认文件已放在接收目录。" % tail)
    path = sorted(matches, key=len)[0]
    try:
        with open(path, "rb") as f:
            data = f.read()
        res = extract_text(data, os.path.basename(path))
        name = os.path.basename(path)
        if res.get("image"):
            return await ctx.reply("文件「%s」：%s。图片内容请用看图功能。" % (name, res.get("meta")))
        if res.get("text") is None:
            return await ctx.reply("文件「%s」（%s）：%s" % (name, res.get("kind"), res.get("meta") or "无法提取文字"))
        content = res["text"].strip()
        if not content:
            return await ctx.reply("文件「%s」（%s）里没有可提取的文字。" % (name, res["kind"]))
        return await ctx.reply("文件「%s」（%s）：\n%s" % (name, res["kind"], content[:12000] + ("\n…（内容过长已截断）" if len(content) > 12000 else "")))
    except Exception as exc:
        return await ctx.reply("读取文件「%s」失败：%s" % (os.path.basename(path), exc))


COMMANDS = {
    "/read_file": read_qq_file,
    "/已收文件": read_qq_file,
}
