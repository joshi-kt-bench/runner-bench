"""Generate a buildable Android project that mirrors a module profile (profile.json).

The profile holds counts only (modules, edges, file/line counts, layouts, resources,
annotations). Every module here is filler code with the same shape: same graph, same
per-file line counts, same DataBinding layouts, KSP processors, resources and manifest
entries. Names are synthetic (bench.mNNN). Output is deterministic.

usage: gen2.py PROFILE OUT [--scale 1.0] [--libs libs.txt]
"""
import argparse
import json
import os
import random
import shutil
import struct
import zlib

AGP, KOTLIN, KSP, HILT = "9.3.2", "2.2.21", "2.2.21-2.0.5", "2.59.2"
V = dict(moshi="1.15.1", room="2.7.1", bom="2025.07.00", coroutines="1.8.1", core="1.15.0", appcompat="1.4.2",
         activity="1.7.2", recycler="1.3.0", constraint="2.2.2", material="1.2.1", rx="2.2.10", rxandroid="2.1.1",
         retrofit="2.9.0", okhttp="4.9.0", glide="4.15.1", timber="5.0.1", lifecycle="2.8.7")
PROD_CFG = {"implementation": "implementation", "api": "api", "compileOnly": "compileOnly",
            "debugImplementation": "implementation", "export": "api"}
LOCALES = ["bn", "gu", "hi", "kn", "ml", "mr", "or", "ta", "te"]


def w(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


def sc(n, scale):
    """Scale a count; keep at least 1 when the original was non-zero."""
    return 0 if n <= 0 else max(1, int(round(n * scale)))


def png_bytes(size, rnd):
    """A valid PNG of roughly `size` bytes (random pixels do not compress)."""
    side = max(8, int((max(size, 200) / 3) ** 0.5))
    raw = b"".join(b"\x00" + bytes(rnd.getrandbits(8) for _ in range(side * 3)) for _ in range(side))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


class Mod:
    def __init__(self, p, scale):
        self.p, self.id = p, p["id"]
        self.n = f"{self.id:03d}"
        self.app = "com.android.application" in p["plugins"]
        grp = "g9" if p["bucket"] == "app" else p["bucket"]
        self.path = ":app" if self.app else f":{grp}:m{self.n}"
        self.pkg = "bench.app" if self.app else f"bench.m{self.n}"
        self.dir = "app" if self.app else os.path.join(grp, "m" + self.n)
        self.hilt = p["hilt"] or self.app
        self.moshi = p["moshi"]
        self.room = p["room"]
        self.compose = p["compose_feat"] or "org.jetbrains.kotlin.plugin.compose" in p["plugins"] or self.app
        self.db = p["databinding"]
        self.ksp = p["ksp"] or self.hilt or self.moshi or self.room
        self.parcelize = p["parcelize"]
        a = p["ann"]
        self.a = {k: sc(v, scale) for k, v in a.items()}
        self.kt_lines = [max(3, int(round(x * scale))) for x in p["kt_lines"]][:max(1, sc(len(p["kt_lines"]), scale))] \
            if scale < 1 else [max(3, x) for x in p["kt_lines"]]
        self.java_lines = int(p["java_lines"] * scale)
        self.java_files = sc(p["java_files"], scale)
        nl = sc(len(p["layouts"]), scale)
        self.layouts = p["layouts"][:nl] if self.db or not any(l["db"] for l in p["layouts"]) else \
            [l for l in p["layouts"] if not l["db"]][:nl]
        if not self.db:
            self.layouts = [dict(l, db=False) for l in self.layouts]
        self.deps = []  # (cfg, Mod)


# ---------------- Kotlin code ----------------

def filler_fun(m, k, dep_call):
    return f"""    fun f{k}(a: Int, b: String?): String {{
        val c = a * {k % 7 + 1} + (b?.length ?: 0)
        val d = when (c % 4) {{ 0 -> "z"; 1 -> b.orEmpty(); 2 -> "y$c"; else -> "x{k}" }}
        if (c > {k % 50 + 10}) return d.uppercase() + {dep_call}
        val e = StringBuilder(d)
        for (i in 0 until c % 5) e.append(i).append(',')
        return e.toString()
    }}
"""


def light_fun(k):
    lam = "        items.forEach { total += it }\n" if k % 6 == 1 else ""
    return f"""
    /** Handles item {k}. */
    fun on{k}(id: Int, title: String?, items: List<Int>): Int {{
        if (title.isNullOrEmpty()) {{
            return seed + 1
        }}
        var total = id
{lam}        return total % {k % 7 + 2}
    }}
"""


def lambda_fun(k):
    return f"""    fun g{k}(items: List<Int>): Map<Int, List<String>> = items
        .filter {{ it % 3 != {k % 3} }}
        .map {{ it * {k % 9 + 1} }}
        .groupBy {{ it % 7 }}
        .mapValues {{ (_, v) -> v.map {{ x -> "v$x" }} }}
"""


class KtWriter:
    """Fill each file to its target line count with the module's annotated units plus filler."""

    def __init__(self, m, root, scale):
        self.m, self.root = m, root
        self.units = []   # (lines, text, imports, entry)
        self.entries = []
        dep_mods = [d for _, d in m.deps if not d.app][:6]
        self.dep_calls = [f"bench.m{d.n}.Exports{d.n}.touch()" for d in dep_mods] or ["0"]

    def dep(self, k):
        return self.dep_calls[k % len(self.dep_calls)]

    def build_units(self):
        m, n, a = self.m, self.m.n, self.m.a
        U = self.units
        jsons = a.get("json", 0) if m.moshi else 0
        for k in range(jsons):
            U.append((f"""@com.squareup.moshi.JsonClass(generateAdapter = true)
data class J{n}_{k}(
    @com.squareup.moshi.Json(name = "id") val id: Int,
    @com.squareup.moshi.Json(name = "name") val name: String,
    @com.squareup.moshi.Json(name = "tags") val tags: List<String> = emptyList(),
    @com.squareup.moshi.Json(name = "price") val price: Long = 0L,
    @com.squareup.moshi.Json(name = "meta") val meta: Map<String, String>? = null,
)
""", f"J{n}_{k}(1, \"a\").name.length"))
        for k in range(max(0, a.get("dataclass", 0) - jsons)):
            U.append((f"""data class D{n}_{k}(val id: Int, val name: String, val flag: Boolean = false, val score: Double = 0.0) {{
    fun bump() = copy(id = id + 1, score = score * 1.5)
}}
""", f"D{n}_{k}(1, \"b\").bump().id"))
        if m.hilt:
            injects = a.get("inject", 0)
            for k in range(injects):
                prev = f"private val prev: S{n}_{k - 1}" if k % 5 else ""
                use = "prev.run(x) + " if k % 5 else ""
                U.append((f"""class S{n}_{k} @javax.inject.Inject constructor({prev}) {{
    fun run(x: Int): Int = {use}x * {k % 11 + 2}
}}
""", f"S{n}_{k}::class.java.name.length"))
            for k in range(a.get("module", 0)):
                U.append((f"""class P{n}_{k} {{ val v = {k} }}

@dagger.Module
@dagger.hilt.InstallIn(dagger.hilt.components.SingletonComponent::class)
object Mod{n}_{k} {{
    @dagger.Provides fun provide(): P{n}_{k} = P{n}_{k}()
}}
""", f"Mod{n}_{k}.provide().v"))
            for k in range(max(0, a.get("entrypoint", 0) - m.p["manifest"]["activity"])):
                if not injects:
                    break
                U.append((f"""@dagger.hilt.EntryPoint
@dagger.hilt.InstallIn(dagger.hilt.components.SingletonComponent::class)
interface Ep{n}_{k} {{
    fun s{n}x{k}(): S{n}_0
}}
""", f"Ep{n}_{k}::class.java.name.length"))
            for k in range(a.get("hiltvm", 0)):
                U.append((f"""@dagger.hilt.android.lifecycle.HiltViewModel
class Vm{n}_{k} @javax.inject.Inject constructor() : androidx.lifecycle.ViewModel() {{
    val state = kotlinx.coroutines.flow.MutableStateFlow({k})
}}
""", f"Vm{n}_{k}::class.java.name.length"))
        if m.room and a.get("entity", 0):
            ents = [f"E{n}_{k}" for k in range(a["entity"])]
            for k, e in enumerate(ents):
                U.append((f"""@androidx.room.Entity
data class {e}(@androidx.room.PrimaryKey val id: Long, val name: String, val updated: Long = 0L)
""", f"{e}(1L, \"e\").id.toInt()"))
            daos = [f"Dao{n}_{k}" for k in range(a.get("dao", 0))]
            for k, d in enumerate(daos):
                e = ents[k % len(ents)]
                U.append((f"""@androidx.room.Dao
interface {d} {{
    @androidx.room.Query("SELECT * FROM {e} WHERE id = :id")
    suspend fun byId(id: Long): {e}?
    @androidx.room.Query("SELECT * FROM {e} ORDER BY updated DESC")
    fun all(): kotlinx.coroutines.flow.Flow<List<{e}>>
    @androidx.room.Insert(onConflict = androidx.room.OnConflictStrategy.REPLACE)
    suspend fun insert(item: {e})
}}
""", f"{d}::class.java.name.length"))
            for k in range(a.get("database", 0)):
                abstr = "\n".join(f"    abstract fun d{i}(): {d}" for i, d in enumerate(daos))
                U.append((f"""@androidx.room.Database(entities = [{", ".join(e + "::class" for e in ents)}], version = 1, exportSchema = false)
abstract class Db{n}_{k} : androidx.room.RoomDatabase() {{
{abstr}
}}
""", f"Db{n}_{k}::class.java.name.length"))
        if m.compose:
            for k in range(a.get("composable", 0)):
                U.append((f"""@androidx.compose.runtime.Composable
fun C{n}_{k}(s: String, onClick: () -> Unit = {{}}) {{
    androidx.compose.foundation.layout.Column {{
        androidx.compose.material.Text(s)
        androidx.compose.foundation.layout.Row {{
            androidx.compose.material.Text("$s {k}")
            androidx.compose.material.Button(onClick = onClick) {{ androidx.compose.material.Text("go") }}
        }}
    }}
}}
""", None))
        for k in range(a.get("sealed", 0)):
            U.append((f"""sealed interface Ev{n}_{k} {{
    data class Add(val id: Int) : Ev{n}_{k}
    data class Remove(val id: Int) : Ev{n}_{k}
    object Clear : Ev{n}_{k}
}}

fun reduce{n}_{k}(s: List<Int>, e: Ev{n}_{k}): List<Int> = when (e) {{
    is Ev{n}_{k}.Add -> s + e.id
    is Ev{n}_{k}.Remove -> s.filterNot {{ it == e.id }}
    Ev{n}_{k}.Clear -> emptyList()
}}
""", f"reduce{n}_{k}(listOf(1), Ev{n}_{k}.Clear).size"))
        for k in range(a.get("suspend", 0)):
            U.append((f"""suspend fun load{n}_{k}(id: Int): String {{
    kotlinx.coroutines.delay(0)
    return "r$id"
}}
""", None))
        for k in range(a.get("inline", 0)):
            U.append((f"""inline fun <reified T> List<Any>.pick{n}_{k}(crossinline f: (T) -> Boolean): List<T> =
    filterIsInstance<T>().filter {{ f(it) }}
""", f"listOf<Any>(1, \"a\").pick{n}_{k}<Int> {{ it > 0 }}.size"))
        if m.parcelize:
            U.append((f"""@kotlinx.parcelize.Parcelize
data class Pz{n}(val id: Int, val name: String) : android.os.Parcelable
""", f"Pz{n}(1, \"p\").id"))

    def write(self):
        m, n = self.m, self.m.n
        self.build_units()
        base = os.path.join(self.root, m.dir, "src/main/java", *m.pkg.split("."))
        units = list(self.units)
        files = list(m.kt_lines)
        fk = 0
        for fi, target in enumerate(files):
            out = [f"package {m.pkg}\n\n"]
            lines = 2
            # spread units evenly over files
            share = len(units) // max(1, len(files) - fi)
            take, units = units[:share], units[share:]
            for text, entry in take:
                out.append(text + "\n")
                lines += text.count("\n") + 1
                if entry:
                    self.entries.append(entry)
            if lines < target:
                cls, ck = 0, 0
                out.append(f"class Logic{n}_{fi}_{cls}(private val seed: Int) {{\n")
                lines += 2
                self.entries.append(f"Logic{n}_{fi}_{cls}(1).f0(1, null).length")
                while lines < target - 1 or ck == 0:
                    if ck % 10 == 9:
                        out.append(lambda_fun(ck))
                        lines += 5
                    elif ck % 2 == 1:
                        t = light_fun(ck)
                        out.append(t)
                        lines += t.count("\n")
                    else:
                        out.append(filler_fun(m, ck, self.dep(fk) if ck % 3 == 0 else "seed"))
                        lines += 8
                    ck += 1
                    fk += 1
                    if ck >= 9 and lines < target - 12:  # ~1 class per 80 lines, like the source
                        cls, ck = cls + 1, 0
                        out.append(f"}}\n\nclass Logic{n}_{fi}_{cls}(private val seed: Int) {{\n")
                        lines += 3
                        self.entries.append(f"Logic{n}_{fi}_{cls}(1).f0(1, null).length")
                out.append("}\n")
            w(os.path.join(base, f"K{n}_{fi}.kt"), "".join(out))


# ---------------- module writer ----------------

def write_module(m, root, rnd, scale, libs):
    n, pkg, d = m.n, m.pkg, os.path.join(root, m.dir)
    main = os.path.join(d, "src/main")
    jdir = os.path.join(main, "java", *pkg.split("."))
    kw = KtWriter(m, root, scale)
    kw.write()
    entries = kw.entries

    # exports, used by dependents
    w(os.path.join(jdir, f"Exports{n}.kt"), f"""package {pkg}

object Exports{n} {{
    fun touch(): Int = {m.id}
}}
""")

    # DataBinding / plain layouts
    layout_names = []
    java_left = m.java_lines
    if m.layouts:
        ldir = os.path.join(main, "res/layout")
        w(os.path.join(ldir, f"m{n}_inc.xml"), """<?xml version="1.0" encoding="utf-8"?>
<TextView xmlns:android="http://schemas.android.com/apk/res/android"
    android:layout_width="wrap_content" android:layout_height="wrap_content" />
""")
        n_adapters = m.a.get("bindingadapter", 0) if m.db else 0
        for li, L in enumerate(m.layouts):
            name = f"m{n}_l{li:04d}"
            db = L["db"] and m.db
            views = max(1, L["views"])
            exprs = L["exprs"] if db else 0
            nvars = max(1, L["vars"]) if db else 0
            body, e_used = [], 0
            for v in range(views - 1):
                attrs = [f'android:id="@+id/{name}_v{v}"' if v < L["ids"] else ""]
                if db:
                    if e_used < exprs:
                        attrs.append(f'android:text="@{{v{v % nvars}.t{v % 8}}}"'); e_used += 1
                    if e_used < exprs and v % 3 == 0:
                        attrs.append(f'android:visibility="@{{v{v % nvars}.flag ? View.VISIBLE : View.GONE}}"'); e_used += 1
                    if e_used < exprs and n_adapters and v % 4 == 1:
                        attrs.append(f'app:m{n}a{v % n_adapters}="@{{v{v % nvars}.t{(v + 1) % 8}}}"'); e_used += 1
                body.append(f'        <TextView android:layout_width="wrap_content" android:layout_height="wrap_content" {" ".join(a for a in attrs if a)} />')
            while db and e_used < exprs:  # put the rest on a final view
                body.append(f'        <TextView android:layout_width="wrap_content" android:layout_height="wrap_content" android:enabled="@{{!v0.flag}}" android:tag="@{{v0.t{e_used % 8}}}" />')
                e_used += 2
            for _ in range(L["includes"]):
                body.append(f'        <include layout="@layout/m{n}_inc" />')
            root_el = ('<LinearLayout android:layout_width="match_parent" android:layout_height="wrap_content" '
                       'android:orientation="vertical">\n' + "\n".join(body) + "\n    </LinearLayout>")
            if db:
                vars_xml = "\n".join(f'        <variable name="v{k}" type="{pkg}.Bvm{n}" />' for k in range(nvars))
                imports = '        <import type="android.view.View" />'
                text = f"""<?xml version="1.0" encoding="utf-8"?>
<layout xmlns:android="http://schemas.android.com/apk/res/android" xmlns:app="http://schemas.android.com/apk/res-auto">
    <data>
{imports}
{vars_xml}
    </data>
    {root_el}
</layout>
"""
                layout_names.append(name)
            else:
                text = f"""<?xml version="1.0" encoding="utf-8"?>
{root_el.replace('<LinearLayout ', '<LinearLayout xmlns:android="http://schemas.android.com/apk/res/android" ', 1)}
"""
            w(os.path.join(ldir, name + ".xml"), text)
        if m.db:
            props = "\n".join(f'    val t{k}: String = "t{k}"' for k in range(8))
            w(os.path.join(jdir, f"Bvm{n}.kt"), f"""package {pkg}

class Bvm{n} {{
{props}
    val flag: Boolean = false
}}
""")
            if layout_names:
                chunks = [layout_names[i:i + 100] for i in range(0, len(layout_names), 100)]
                funs = []
                for ci, ch in enumerate(chunks):
                    body = "\n".join(
                        "        " + "".join(p.capitalize() for p in ln.split("_")) + "Binding.inflate(i),"
                        for ln in ch)
                    funs.append(f"""    fun inflate{ci}(i: android.view.LayoutInflater): List<androidx.databinding.ViewDataBinding> = listOf(
{body}
    )
""")
                calls = " + ".join(f"inflate{ci}(i).size" for ci in range(len(chunks)))
                w(os.path.join(jdir, f"Bindings{n}.kt"), f"""package {pkg}

import {pkg}.databinding.*

object Bindings{n} {{
{"".join(funs)}    fun all(i: android.view.LayoutInflater): Int = {calls}
}}
""")
            # Java: binding adapters, then plain classes up to the Java line budget
            java_left = m.java_lines
            if n_adapters:
                meth = "\n".join(f"""    @BindingAdapter("m{n}a{k}")
    public static void setM{n}a{k}(View view, String value) {{
        view.setTag(value);
        view.setContentDescription(value == null ? "" : value + "{k}");
    }}
""" for k in range(n_adapters))
                txt = f"""package {pkg};

import android.view.View;
import androidx.databinding.BindingAdapter;

public final class Adapters{n} {{
    private Adapters{n}() {{}}

{meth}}}
"""
                w(os.path.join(jdir, f"Adapters{n}.java"), txt)
                java_left -= txt.count("\n")
    jf = max(0, m.java_files - (1 if (m.db and m.a.get("bindingadapter", 0)) else 0))
    for j in range(jf):
        target = max(10, java_left // max(1, jf - j))
        body, ln = [], 0
        k = 0
        while ln < target - 4:
            body.append(f"""    public static int f{k}(int a, String b) {{
        int c = a * {k % 7 + 1} + (b == null ? 0 : b.length());
        if (c % 3 == 0) return c + {k};
        StringBuilder s = new StringBuilder();
        for (int i = 0; i < c % 5; i++) s.append(i);
        return s.length() + c;
    }}
""")
            ln += 8
            k += 1
        w(os.path.join(jdir, f"Jv{n}_{j}.java"), f"package {pkg};\n\npublic final class Jv{n}_{j} {{\n" + "".join(body) + "}\n")
        java_left -= target

    # resources
    res = os.path.join(main, "res")
    vals = m.p["values"]
    strings = sc(vals.get("string", 0), scale)
    if strings:
        rows = "\n".join(f'    <string name="m{n}_s{k}">Text {k} for screen {n}</string>' for k in range(strings))
        w(os.path.join(res, "values/strings.xml"), f"<resources>\n{rows}\n</resources>\n")
        for loc in LOCALES[:m.p["locales"]]:
            w(os.path.join(res, f"values-{loc}/strings.xml"), f"<resources>\n{rows}\n</resources>\n")
    other = []
    other += [f'    <color name="m{n}_c{k}">#FF{(k * 2654435761) & 0xFFFFFF:06X}</color>' for k in range(sc(vals.get("color", 0), scale))]
    other += [f'    <dimen name="m{n}_d{k}">{k % 48 + 1}dp</dimen>' for k in range(sc(vals.get("dimen", 0), scale))]
    other += [f'    <integer name="m{n}_i{k}">{k}</integer>' for k in range(sc(vals.get("integer", 0), scale))]
    other += [f'    <bool name="m{n}_b{k}">true</bool>' for k in range(sc(vals.get("bool", 0), scale))]
    other += [f'    <plurals name="m{n}_p{k}"><item quantity="one">%d item</item><item quantity="other">%d items</item></plurals>'
              for k in range(sc(vals.get("plurals", 0), scale))]
    other += [f'    <string-array name="m{n}_a{k}"><item>a</item><item>b</item></string-array>'
              for k in range(sc(vals.get("string-array", 0) + vals.get("array", 0), scale))]
    other += [f'    <attr name="m{n}at{k}" format="string" />' for k in range(sc(vals.get("attr", 0), scale))]
    other += [f'    <declare-styleable name="M{n}Sty{k}"><attr name="m{n}ds{k}" format="dimension" /></declare-styleable>'
              for k in range(sc(vals.get("declare-styleable", 0), scale))]
    other += [f'    <style name="M{n}_Style{k}"><item name="android:textSize">{k % 20 + 10}sp</item><item name="android:textColor">#FF333333</item></style>'
              for k in range(sc(vals.get("style", 0), scale))]
    if other:
        w(os.path.join(res, "values/values.xml"), "<resources>\n" + "\n".join(other) + "\n</resources>\n")
    rt = m.p["res_types"]
    img_n = sum(v for k, v in rt.items() if k.split(":")[-1] in ("png", "webp", "jpg"))
    img_each = (m.p["img_kb"] * 1024 // img_n) if img_n else 0
    for key, cnt in rt.items():
        cnt = sc(cnt, scale)
        base, _, ext = key.partition(":")
        for k in range(cnt):
            if base == "drawable" and ext == "xml":
                w(os.path.join(res, f"drawable/m{n}_v{k}.xml"), f"""<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="24dp" android:height="24dp" android:viewportWidth="24" android:viewportHeight="24">
    <path android:fillColor="#FF{k % 256:02X}8800" android:pathData="M{k % 12},2 L22,{k % 20 + 2} L2,22 Z M12,{k % 9}a3,3 0 1,0 0.1,0z" />
</vector>
""")
            elif base in ("drawable", "mipmap") and ext in ("png", "webp", "jpg"):
                w(os.path.join(res, f"{base}-xxhdpi/m{n}_{base[0]}{k}.png"), png_bytes(img_each, rnd), "wb")
            elif base == "mipmap" and ext == "xml":
                pass  # adaptive icons need foreground assets; skipped
            elif base == "anim":
                w(os.path.join(res, f"anim/m{n}_an{k}.xml"),
                  f'<alpha xmlns:android="http://schemas.android.com/apk/res/android" android:duration="{200 + k}" android:fromAlpha="0" android:toAlpha="1" />\n')
            elif base == "animator":
                w(os.path.join(res, f"animator/m{n}_ar{k}.xml"),
                  f'<objectAnimator xmlns:android="http://schemas.android.com/apk/res/android" android:duration="{300 + k}" android:propertyName="alpha" android:valueFrom="0" android:valueTo="1" />\n')
            elif base == "color":
                w(os.path.join(res, f"color/m{n}_cs{k}.xml"), """<selector xmlns:android="http://schemas.android.com/apk/res/android">
    <item android:state_pressed="true" android:color="#FF000000" />
    <item android:color="#FF888888" />
</selector>
""")
            elif base == "menu":
                w(os.path.join(res, f"menu/m{n}_mn{k}.xml"), f"""<menu xmlns:android="http://schemas.android.com/apk/res/android">
    <item android:id="@+id/m{n}_mi{k}" android:title="Item {k}" />
</menu>
""")
            elif base == "raw":
                w(os.path.join(res, f"raw/m{n}_r{k}.json"),
                  json.dumps({"v": "5.7.4", "fr": 30, "ip": 0, "op": 60, "w": 100, "h": 100,
                              "layers": [{"ty": 4, "ind": i, "ks": {"o": {"a": 0, "k": 100}}} for i in range(40)]}))
            elif base == "xml":
                w(os.path.join(res, f"xml/m{n}_x{k}.xml"), '<paths><files-path name="f" path="." /></paths>\n')
    if m.p["assets_kb"]:
        w(os.path.join(main, f"assets/m{n}.bin"), bytes(rnd.getrandbits(8) for _ in range(int(m.p["assets_kb"] * 1024 * scale))), "wb")

    # manifest: activities, services, receivers
    mf = m.p["manifest"]
    comps = []
    for k in range(mf["activity"]):
        ep = "@dagger.hilt.android.AndroidEntryPoint\n" if m.hilt and k < m.a.get("entrypoint", 0) else ""
        inj = f"    @javax.inject.Inject lateinit var s: S{n}_0\n" if ep and m.a.get("inject", 0) else ""
        w(os.path.join(jdir, f"Act{n}_{k}.kt"), f"""package {pkg}

{ep}class Act{n}_{k} : androidx.appcompat.app.AppCompatActivity() {{
{inj}    override fun onCreate(savedInstanceState: android.os.Bundle?) {{
        super.onCreate(savedInstanceState)
        title = "a{k}"
    }}
}}
""")
        comps.append(f'        <activity android:name="{pkg}.Act{n}_{k}" android:exported="false" />')
    for k in range(mf["service"]):
        w(os.path.join(jdir, f"Svc{n}_{k}.kt"), f"""package {pkg}

class Svc{n}_{k} : android.app.Service() {{
    override fun onBind(intent: android.content.Intent?): android.os.IBinder? = null
}}
""")
        comps.append(f'        <service android:name="{pkg}.Svc{n}_{k}" android:exported="false" />')
    for k in range(mf["receiver"]):
        w(os.path.join(jdir, f"Rcv{n}_{k}.kt"), f"""package {pkg}

class Rcv{n}_{k} : android.content.BroadcastReceiver() {{
    override fun onReceive(context: android.content.Context?, intent: android.content.Intent?) = Unit
}}
""")
        comps.append(f'        <receiver android:name="{pkg}.Rcv{n}_{k}" android:exported="false" />')
    if not m.app:
        w(os.path.join(main, "AndroidManifest.xml"), """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application>
""" + "\n".join(comps) + "\n    </application>\n</manifest>\n")

    # registry: makes every generated unit reachable for R8 (like real code reached from screens)
    dep_regs = [f"bench.m{dd.n}.Registry{dd.n}.run(i)" for _, dd in m.deps if not dd.app]
    calls = entries + dep_regs
    if m.db and layout_names:
        calls.append(f"(if (i != null) Bindings{n}.all(i) else 0)")
    chunks = [calls[i:i + 150] for i in range(0, len(calls), 150)] or [["0"]]
    funs = "".join(f"    private fun r{ci}(i: android.view.LayoutInflater?): Int {{\n        var s = 0\n"
                   + "".join(f"        s += {c}\n" for c in ch) + "        return s\n    }\n" for ci, ch in enumerate(chunks))
    w(os.path.join(jdir, f"Registry{n}.kt"), f"""package {pkg}

object Registry{n} {{
{funs}    fun run(i: android.view.LayoutInflater?): Int = {" + ".join(f"r{ci}(i)" for ci in range(len(chunks)))}
}}
""")
    if m.compose and not m.app:
        comp_calls = "\n".join(f'    C{n}_{k}("x")' for k in range(m.a.get("composable", 0)))
        w(os.path.join(jdir, f"Root{n}.kt"), f"""package {pkg}

@androidx.compose.runtime.Composable
fun Root{n}() {{
{comp_calls}
}}
""")

    # proguard consumer rules, same line count
    pl = sc(m.p["proguard_lines"], scale)
    if not m.app:
        w(os.path.join(d, "consumer-rules.pro"), "# rules\n" +  "".join(f"-keepnames class {pkg}.J{n}_{k % max(1, m.a.get('json', 1))}\n" if m.moshi and m.a.get("json") else f"-keepnames class {pkg}.Exports{n}\n" for k in range(pl)))

    write_gradle(m, d, libs)
    return dep_regs


def lib_lines(m):
    L = [f"org.jetbrains.kotlinx:kotlinx-coroutines-android:{V['coroutines']}",
         f"androidx.core:core-ktx:{V['core']}", f"androidx.appcompat:appcompat:{V['appcompat']}",
         f"androidx.activity:activity:{V['activity']}", f"androidx.recyclerview:recyclerview:{V['recycler']}",
         f"androidx.constraintlayout:constraintlayout:{V['constraint']}", f"com.google.android.material:material:{V['material']}",
         f"io.reactivex.rxjava2:rxjava:{V['rx']}", f"io.reactivex.rxjava2:rxandroid:{V['rxandroid']}",
         f"com.squareup.retrofit2:retrofit:{V['retrofit']}", f"com.squareup.okhttp3:okhttp:{V['okhttp']}",
         f"com.github.bumptech.glide:glide:{V['glide']}", f"com.jakewharton.timber:timber:{V['timber']}",
         "javax.inject:javax.inject:1", f"androidx.lifecycle:lifecycle-viewmodel-ktx:{V['lifecycle']}"]
    d = [f"    implementation '{x}'" for x in L]
    if m.moshi:
        d += [f"    implementation 'com.squareup.moshi:moshi:{V['moshi']}'", f"    ksp 'com.squareup.moshi:moshi-kotlin-codegen:{V['moshi']}'"]
    if m.hilt:
        d += [f"    implementation 'com.google.dagger:hilt-android:{HILT}'", f"    ksp 'com.google.dagger:hilt-compiler:{HILT}'"]
    if m.room:
        d += [f"    implementation 'androidx.room:room-runtime:{V['room']}'", f"    implementation 'androidx.room:room-ktx:{V['room']}'",
              f"    ksp 'androidx.room:room-compiler:{V['room']}'"]
    if m.compose:
        d += [f"    implementation platform('androidx.compose:compose-bom:{V['bom']}')",
              "    implementation 'androidx.compose.ui:ui'", "    implementation 'androidx.compose.foundation:foundation'",
              "    implementation 'androidx.compose.material:material'"]
    return d


def write_gradle(m, d, libs):
    plugins = ["com.android.application" if m.app else "com.android.library", "org.jetbrains.kotlin.android"]
    if m.ksp:
        plugins.append("com.google.devtools.ksp")
    if m.compose:
        plugins.append("org.jetbrains.kotlin.plugin.compose")
    if m.hilt:
        plugins.append("com.google.dagger.hilt.android")
    if m.parcelize:
        plugins.append("org.jetbrains.kotlin.plugin.parcelize")
    out = [f"apply plugin: '{p}'" for p in plugins]
    app_cfg = ""
    if m.app:
        app_cfg = f"""
        applicationId '{m.pkg}'
        versionCode 1
        versionName '1.0'
        multiDexEnabled true"""
    bt = ""
    if m.app:
        bt = """
    buildTypes {
        debug {
            minifyEnabled minify
            shrinkResources minify
            debuggable !minify
            proguardFiles getDefaultProguardFile('proguard-android-optimize.txt'), 'proguard-rules.pro'
        }
    }"""
    else:
        bt = """
    defaultConfig { consumerProguardFiles 'consumer-rules.pro' }"""
    out.append(("boolean minify = hasProperty('minify') ? property('minify').toBoolean() : false\n" if m.app else "") + f"""
android {{
    namespace '{m.pkg}'
    compileSdk 36
    defaultConfig {{
        minSdk 23{app_cfg}
    }}
    compileOptions {{
        sourceCompatibility JavaVersion.VERSION_17
        targetCompatibility JavaVersion.VERSION_17
    }}
    buildFeatures {{
        dataBinding {str(m.db).lower()}
        compose {str(m.compose).lower()}
    }}{bt}
}}
""")
    deps = [f"    {cfg} project('{dd.path}')" for cfg, dd in m.deps]
    deps += lib_lines(m)
    if m.app:
        deps += [f"    implementation '{c}'" for c in libs]
    out.append("dependencies {\n" + "\n".join(deps) + "\n}\n")
    w(os.path.join(d, "build.gradle"), "\n".join(out))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("profile")
    a.add_argument("out")
    a.add_argument("--scale", type=float, default=1.0)
    a.add_argument("--libs", help="file with group:artifact:version lines for :app")
    o = a.parse_args()
    prof = json.load(open(o.profile))
    root = o.out
    if os.path.exists(root):
        shutil.rmtree(root)
    rnd = random.Random(42)

    mods = {}
    for p in prof:
        if "com.android.test" in p["plugins"]:
            continue  # benchmark/test-only modules are not part of bundleDebug
        mods[p["id"]] = Mod(p, o.scale)
    app = next(m for m in mods.values() if m.app)
    # edges: production configurations only; dynamic features become libraries the app depends on
    for m in mods.values():
        seen = set()
        for cfg, t in m.p["edges"]:
            if cfg in PROD_CFG and t in mods and t != m.id and not mods[t].app and t not in seen:
                seen.add(t)
                m.deps.append((PROD_CFG[cfg], mods[t]))
    for m in mods.values():
        if m.p["dfm"] and m is not app and all(dd is not m for _, dd in app.deps):
            app.deps.append(("implementation", m))
    # keep only modules bundleDebug builds: the app's dependency closure
    keep, stack = {app.id}, [app]
    while stack:
        for _, dd in stack.pop().deps:
            if dd.id not in keep:
                keep.add(dd.id)
                stack.append(dd)
    mods = {k: v for k, v in mods.items() if k in keep}
    # break any cycle (none expected) with a DFS
    state = {}

    def dfs(m):
        state[m.id] = 1
        for e in list(m.deps):
            s = state.get(e[1].id)
            if s == 1:
                m.deps.remove(e)
            elif s is None:
                dfs(e[1])
        state[m.id] = 2
    import sys
    sys.setrecursionlimit(10000)
    dfs(app)

    libs = [l.strip() for l in open(o.libs)] if o.libs else []
    libs = [l for l in libs if l and not l.startswith("#")]
    for m in mods.values():
        write_module(m, root, rnd, o.scale, libs)

    # app: application, main activity, hilt root, compose roots of direct deps
    jdir = os.path.join(root, "app/src/main/java/bench/app")
    regs = f"Registry{app.n}.run(layoutInflater)"
    roots = "\n".join(f"            bench.m{dd.n}.Root{dd.n}()" for _, dd in app.deps if dd.compose)
    w(os.path.join(jdir, "BenchApp.kt"), f"""package bench.app

import androidx.activity.compose.setContent

@dagger.hilt.android.HiltAndroidApp
class BenchApp : android.app.Application()

@dagger.hilt.android.AndroidEntryPoint
class MainActivity : androidx.activity.ComponentActivity() {{
    override fun onCreate(savedInstanceState: android.os.Bundle?) {{
        super.onCreate(savedInstanceState)
        val total = {regs}
        title = "t$total"
        setContent {{
{roots}
        }}
    }}
}}
""")
    app_acts = "\n".join(f'        <activity android:name="bench.app.Act{app.n}_{k}" android:exported="false" />'
                         for k in range(app.p["manifest"]["activity"]))
    w(os.path.join(root, "app/src/main/AndroidManifest.xml"), f"""<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:name="bench.app.BenchApp" android:label="bench" android:theme="@style/Theme.AppCompat.Light">
        <activity android:name="bench.app.MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
{app_acts}
    </application>
</manifest>
""")
    with open(os.path.join(root, "app/build.gradle"), "a") as f:
        f.write(f"\ndependencies {{\n    implementation 'androidx.activity:activity-compose:{V['activity']}'\n}}\n")
    w(os.path.join(root, "app/proguard-rules.pro"), "-dontwarn **\n-keep class bench.app.** { *; }\n")
    if not app.compose:
        # MainActivity uses setContent: make sure the app compiles Compose
        pass

    w(os.path.join(root, "settings.gradle"), """pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositories { google(); mavenCentral() }
}
rootProject.name = 'twin'
""" + "".join(f"include '{m.path}'\n" for m in sorted(mods.values(), key=lambda m: m.path)))
    w(os.path.join(root, "build.gradle"), f"""plugins {{
    id 'com.android.application' version '{AGP}' apply false
    id 'com.android.library' version '{AGP}' apply false
    id 'org.jetbrains.kotlin.android' version '{KOTLIN}' apply false
    id 'org.jetbrains.kotlin.plugin.compose' version '{KOTLIN}' apply false
    id 'org.jetbrains.kotlin.plugin.parcelize' version '{KOTLIN}' apply false
    id 'com.google.devtools.ksp' version '{KSP}' apply false
    id 'com.google.dagger.hilt.android' version '{HILT}' apply false
}}
""")
    # same flags as the source project's gradle.properties; JVM args are passed by the bench script (CI values)
    w(os.path.join(root, "gradle.properties"), """org.gradle.jvmargs=-Xmx8g -XX:+UseParallelGC -Dfile.encoding=UTF-8
org.gradle.parallel=true
org.gradle.caching=false
org.gradle.configuration-cache=false
android.useAndroidX=true
android.defaults.databinding.addKtx=false
android.nonTransitiveRClass=true
android.enableR8.fullMode=true
android.disableMinifyLocalDependenciesForLibraries=false
android.r8.optimizedResourceShrinking=true
android.uniquePackageNames=false
android.dependency.useConstraints=true
android.r8.strictFullModeForKeepRules=false
android.builtInKotlin=false
android.newDsl=false
kotlin.code.style=official
""")
    wrap = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "synth", "wrapper")
    shutil.copytree(os.path.join(wrap, "gradle"), os.path.join(root, "gradle"))
    shutil.copy2(os.path.join(wrap, "gradlew"), root)
    kt = sum(len(m.kt_lines) for m in mods.values())
    print(f"modules={len(mods)} kt_files~{kt} layouts={sum(len(m.layouts) for m in mods.values())}")


if __name__ == "__main__":
    main()
