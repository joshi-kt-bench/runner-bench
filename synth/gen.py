"""Generate a synthetic Android project shaped like a large modular app.

Buckets: foundation (core api/impl, ui), services, feature api/impl pairs, one :app.
Code uses the same toolchain work as the real app: Kotlin, KSP (Moshi, Hilt), Compose,
Android resources, and a Hilt component in :app. Output is deterministic.

usage: gen.py OUT --features N --services N --files N
"""
import argparse
import os
import shutil

AGP, KOTLIN, KSP, HILT = "9.3.2", "2.2.21", "2.2.21-2.0.5", "2.59.2"
MOSHI, COMPOSE_BOM, ACTIVITY_COMPOSE, COROUTINES = "1.15.1", "2025.07.00", "1.7.2", "1.9.0"


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text.lstrip("\n"))


# ---------- Gradle ----------

def module_gradle(kind, namespace, deps, hilt, compose, moshi):
    plugins = ["com.android.application" if kind == "app" else "com.android.library",
               "org.jetbrains.kotlin.android", "com.google.devtools.ksp"]
    if compose:
        plugins.append("org.jetbrains.kotlin.plugin.compose")
    if hilt:
        plugins.append("com.google.dagger.hilt.android")
    lines = [f"apply plugin: '{p}'" for p in plugins]
    app_cfg = f"\n        applicationId '{namespace}'\n        versionCode 1\n        versionName '1.0'" if kind == "app" else ""
    lines.append(f"""
android {{
    namespace '{namespace}'
    compileSdk 36
    defaultConfig {{
        minSdk 24{app_cfg}
    }}
    compileOptions {{
        sourceCompatibility JavaVersion.VERSION_17
        targetCompatibility JavaVersion.VERSION_17
    }}
    buildFeatures {{
        compose {str(compose).lower()}
    }}
}}
""")
    d = [f"    implementation project('{p}')" for p in deps]
    d.append(f"    implementation 'org.jetbrains.kotlinx:kotlinx-coroutines-core:{COROUTINES}'")
    if moshi:
        d += [f"    implementation 'com.squareup.moshi:moshi:{MOSHI}'",
              f"    ksp 'com.squareup.moshi:moshi-kotlin-codegen:{MOSHI}'"]
    if hilt:
        d += [f"    implementation 'com.google.dagger:hilt-android:{HILT}'",
              f"    ksp 'com.google.dagger:hilt-compiler:{HILT}'"]
    if compose:
        d += [f"    implementation platform('androidx.compose:compose-bom:{COMPOSE_BOM}')",
              "    implementation 'androidx.compose.ui:ui'",
              "    implementation 'androidx.compose.foundation:foundation'",
              "    implementation 'androidx.compose.material3:material3'"]
    if kind == "app":
        d.append(f"    implementation 'androidx.activity:activity-compose:{ACTIVITY_COMPOSE}'")
    lines.append("dependencies {\n" + "\n".join(d) + "\n}\n")
    return "\n".join(lines)


# ---------- Kotlin templates ----------

def api_dto(pkg, tag, i):
    return f"""
package {pkg}

import com.squareup.moshi.Json
import com.squareup.moshi.JsonClass

@JsonClass(generateAdapter = true)
data class Item{tag}_{i}(
    @Json(name = "id") val id: Int,
    @Json(name = "name") val name: String,
    @Json(name = "tags") val tags: List<String> = emptyList(),
    @Json(name = "price") val price: Long = 0L,
    @Json(name = "meta") val meta: Map<String, String> = emptyMap(),
)

@JsonClass(generateAdapter = true)
data class Page{tag}_{i}(
    @Json(name = "items") val items: List<Item{tag}_{i}>,
    @Json(name = "cursor") val cursor: String?,
    @Json(name = "total") val total: Int,
)

interface Repo{tag}_{i} {{
    suspend fun page(cursor: String?): Page{tag}_{i}
    fun cached(): List<Item{tag}_{i}>
}}
"""


def impl_repo(pkg, api_pkg, tag, i, core_pkg, upstream):
    up_param = f",\n    private val upstream: {upstream[0]}.Repo{upstream[1]}_0" if upstream else ""
    up_use = "upstream.cached().size" if upstream else "0"
    return f"""
package {pkg}

import {api_pkg}.Item{tag}_{i}
import {api_pkg}.Page{tag}_{i}
import {api_pkg}.Repo{tag}_{i}
import {core_pkg}.CoreService
import javax.inject.Inject
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map

class RepoImpl{tag}_{i} @Inject constructor(
    private val core: CoreService{up_param},
) : Repo{tag}_{i} {{
    private val state = MutableStateFlow<List<Item{tag}_{i}>>(emptyList())

    override suspend fun page(cursor: String?): Page{tag}_{i} {{
        val base = core.seed() + {up_use}
        val items = (0 until 20).map {{ n ->
            Item{tag}_{i}(id = base + n, name = "item$n", tags = listOf("t${{n % 4}}"), price = n * 11L)
        }}
        state.value = state.value + items
        return Page{tag}_{i}(items, cursor?.let {{ it + "x" }}, state.value.size)
    }}

    override fun cached(): List<Item{tag}_{i}> = state.value

    fun totals(): Flow<Map<String, Long>> = state.map {{ list ->
        list.groupBy {{ it.tags.firstOrNull() ?: "none" }}.mapValues {{ (_, v) -> v.sumOf {{ it.price }} }}
    }}
}}
"""


def impl_logic(pkg, api_pkg, tag, i):
    return f"""
package {pkg}

import {api_pkg}.Item{tag}_{i}

sealed interface Event{tag}_{i} {{
    data class Added(val item: Item{tag}_{i}) : Event{tag}_{i}
    data class Removed(val id: Int) : Event{tag}_{i}
    data class Renamed(val id: Int, val name: String) : Event{tag}_{i}
    object Cleared : Event{tag}_{i}
}}

data class UiState{tag}_{i}(
    val title: String = "",
    val items: List<Item{tag}_{i}> = emptyList(),
    val loading: Boolean = false,
    val error: String? = null,
)

class Reducer{tag}_{i} {{
    fun reduce(state: UiState{tag}_{i}, event: Event{tag}_{i}): UiState{tag}_{i} = when (event) {{
        is Event{tag}_{i}.Added -> state.copy(items = state.items + event.item)
        is Event{tag}_{i}.Removed -> state.copy(items = state.items.filterNot {{ it.id == event.id }})
        is Event{tag}_{i}.Renamed -> state.copy(items = state.items.map {{
            if (it.id == event.id) it.copy(name = event.name) else it
        }})
        Event{tag}_{i}.Cleared -> state.copy(items = emptyList())
    }}

    fun <T : Comparable<T>> sorted(state: UiState{tag}_{i}, key: (Item{tag}_{i}) -> T): UiState{tag}_{i} =
        state.copy(items = state.items.sortedBy(key))

    fun summary(state: UiState{tag}_{i}): String = buildString {{
        state.items
            .filter {{ it.price > 10 }}
            .groupBy {{ it.tags.firstOrNull() ?: "none" }}
            .mapValues {{ (_, v) -> v.sumOf {{ it.price }} }}
            .forEach {{ (k, v) -> append(k).append('=').append(v).append(';') }}
    }}
}}

fun Item{tag}_{i}.discounted(percent: Int): Item{tag}_{i} = copy(price = price * (100 - percent) / 100)

inline fun <reified T> List<Item{tag}_{i}>.project(tag: String, crossinline f: (Item{tag}_{i}) -> T): List<T> =
    filter {{ tag in it.tags }}.map {{ f(it) }}
"""


def impl_screen(pkg, tag, i, res_pkg):
    return f"""
package {pkg}

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import {res_pkg}.R

@Composable
fun Screen{tag}_{i}(state: UiState{tag}_{i}, onEvent: (Event{tag}_{i}) -> Unit, modifier: Modifier = Modifier) {{
    var selected by remember {{ mutableIntStateOf(-1) }}
    Column(modifier.padding(16.dp)) {{
        Text(stringResource(R.string.title_{tag}_{i}))
        if (state.loading) Text(stringResource(R.string.loading_{tag}_{i}))
        state.error?.let {{ Text(it) }}
        LazyColumn {{
            items(state.items, key = {{ it.id }}) {{ item ->
                Row(Modifier.clickable {{ selected = item.id }}.padding(8.dp)) {{
                    Text(item.name)
                    Spacer(Modifier.width(8.dp))
                    Text(if (item.id == selected) "* ${{item.price}}" else "${{item.price}}")
                }}
            }}
        }}
        Button(onClick = {{ onEvent(Event{tag}_{i}.Cleared) }}) {{ Text(stringResource(R.string.clear_{tag}_{i})) }}
    }}
}}
"""


def strings_xml(tag, n):
    rows = []
    for i in range(n):
        rows += [f'    <string name="title_{tag}_{i}">Title {tag} {i}</string>',
                 f'    <string name="loading_{tag}_{i}">Loading {tag} {i}</string>',
                 f'    <string name="clear_{tag}_{i}">Clear {tag} {i}</string>']
    return "<resources>\n" + "\n".join(rows) + "\n</resources>\n"


def binds_module(pkg, api_pkg, tag, n):
    binds = "\n".join(f"    @Binds abstract fun bind{i}(impl: RepoImpl{tag}_{i}): {api_pkg}.Repo{tag}_{i}" for i in range(n))
    return f"""
package {pkg}

import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent

@Module
@InstallIn(SingletonComponent::class)
abstract class Binds{tag} {{
{binds}
}}
"""


# ---------- project ----------

def src(root, mod_path):
    return os.path.join(root, *mod_path.strip(":").split(":"), "src/main")


def kt(root, mod_path, pkg, name, text):
    w(os.path.join(src(root, mod_path), "java", *pkg.split("."), name + ".kt"), text)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("out")
    a.add_argument("--features", type=int, default=2)
    a.add_argument("--services", type=int, default=1)
    a.add_argument("--files", type=int, default=3, help="files of each kind per feature impl")
    o = a.parse_args()
    root = o.out
    if os.path.exists(root):
        shutil.rmtree(root)
    modules = {}

    def module(path, **kw):
        modules[path] = kw

    core_api, core_impl, ui = ":foundation:core:api", ":foundation:core:impl", ":foundation:ui"
    core_pkg = "bench.foundation.core.api"
    module(core_api, kind="lib", ns=core_pkg, deps=[], hilt=False, compose=False, moshi=True)
    kt(root, core_api, core_pkg, "CoreService", f"""
package {core_pkg}

interface CoreService {{
    fun seed(): Int
    fun config(key: String): String?
}}
""")
    for i in range(o.files * 5):  # one DTO per core:impl logic file
        kt(root, core_api, core_pkg, f"CoreDto{i}", api_dto(core_pkg, "Core", i))

    cimpl_pkg = "bench.foundation.core.impl"
    module(core_impl, kind="lib", ns=cimpl_pkg, deps=[core_api], hilt=True, compose=False, moshi=True)
    kt(root, core_impl, cimpl_pkg, "CoreServiceImpl", f"""
package {cimpl_pkg}

import {core_pkg}.CoreService
import dagger.Binds
import dagger.Module
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class CoreServiceImpl @Inject constructor() : CoreService {{
    private val values = HashMap<String, String>()
    override fun seed(): Int = values.size + 7
    override fun config(key: String): String? = values[key]
}}

@Module
@InstallIn(SingletonComponent::class)
abstract class CoreBinds {{
    @Binds abstract fun core(impl: CoreServiceImpl): CoreService
}}
""")
    for i in range(o.files * 5):  # the big shared module
        kt(root, core_impl, cimpl_pkg, f"CoreLogic{i}", impl_logic(cimpl_pkg, core_pkg, "Core", i))

    ui_pkg = "bench.foundation.ui"
    module(ui, kind="lib", ns=ui_pkg, deps=[], hilt=False, compose=True, moshi=False)
    kt(root, ui, ui_pkg, "Theme", f"""
package {ui_pkg}

import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable

@Composable
fun BenchTheme(content: @Composable () -> Unit) = MaterialTheme(content = content)
""")

    services = []
    for s in range(o.services):
        path, pkg = f":service:s{s:02d}", f"bench.service.s{s:02d}"
        services.append(path)
        module(path, kind="lib", ns=pkg, deps=[core_api], hilt=True, compose=False, moshi=True)
        kt(root, path, pkg, "Service", f"""
package {pkg}

import {core_pkg}.CoreService
import javax.inject.Inject

class Service{s:02d} @Inject constructor(private val core: CoreService) {{
    fun run(x: Int): Int = core.seed() * x
}}
""")
        for i in range(o.files):
            kt(root, path, pkg, f"Dto{i}", api_dto(pkg, f"S{s:02d}", i))

    impls = []
    for f in range(o.features):
        tag = f"F{f:02d}"
        api, impl = f":feature:f{f:02d}:api", f":feature:f{f:02d}:impl"
        api_pkg, impl_pkg = f"bench.feature.f{f:02d}.api", f"bench.feature.f{f:02d}.impl"
        module(api, kind="lib", ns=api_pkg, deps=[core_api], hilt=False, compose=False, moshi=True)
        for i in range(o.files):
            kt(root, api, api_pkg, f"Api{i}", api_dto(api_pkg, tag, i))
        # depend on up to 3 lower features' api (a DAG, so the Hilt graph has no cycles)
        ups = [g for g in (f - 1, f - 3, f - 7) if g >= 0]
        deps = [api, core_api, ui] + [f":feature:f{g:02d}:api" for g in ups] + services[f % max(1, len(services)):][:2]
        module(impl, kind="lib", ns=impl_pkg, deps=deps, hilt=True, compose=True, moshi=True)
        for i in range(o.files):
            up = (f"bench.feature.f{ups[0]:02d}.api", f"F{ups[0]:02d}") if ups and i == 0 else None
            kt(root, impl, impl_pkg, f"RepoImpl{i}", impl_repo(impl_pkg, api_pkg, tag, i, core_pkg, up))
            kt(root, impl, impl_pkg, f"Logic{i}", impl_logic(impl_pkg, api_pkg, tag, i))
            kt(root, impl, impl_pkg, f"Screen{i}", impl_screen(impl_pkg, tag, i, impl_pkg))
        kt(root, impl, impl_pkg, "Binds", binds_module(impl_pkg, api_pkg, tag, o.files))
        w(os.path.join(src(root, impl), "res/values/strings.xml"), strings_xml(tag, o.files))
        impls.append((impl, api_pkg, tag))

    app_pkg = "bench.app"
    module(":app", kind="app", ns=app_pkg, deps=[core_api, core_impl, ui] + services + [p for p, _, _ in impls]
           + [f":feature:f{f:02d}:api" for f in range(o.features)], hilt=True, compose=True, moshi=False)
    injects = "\n".join(f"    @Inject lateinit var repo{n}: {api_pkg}.Repo{tag}_0" for n, (_, api_pkg, tag) in enumerate(impls))
    kt(root, ":app", app_pkg, "BenchApp", f"""
package {app_pkg}

import android.app.Application
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.Text
import bench.foundation.ui.BenchTheme
import dagger.hilt.android.AndroidEntryPoint
import dagger.hilt.android.HiltAndroidApp
import javax.inject.Inject

@HiltAndroidApp
class BenchApp : Application()

@AndroidEntryPoint
class MainActivity : ComponentActivity() {{
{injects}

    override fun onCreate(savedInstanceState: Bundle?) {{
        super.onCreate(savedInstanceState)
        setContent {{ BenchTheme {{ Text("bench") }} }}
    }}
}}
""")
    w(os.path.join(src(root, ":app"), "AndroidManifest.xml"), f"""
<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <application android:name="{app_pkg}.BenchApp" android:label="bench">
        <activity android:name="{app_pkg}.MainActivity" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
""")

    for path, m in modules.items():
        w(os.path.join(root, *path.strip(":").split(":"), "build.gradle"),
          module_gradle(m["kind"], m["ns"], m["deps"], m["hilt"], m["compose"], m["moshi"]))

    w(os.path.join(root, "settings.gradle"), """
pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositories { google(); mavenCentral() }
}
rootProject.name = 'synth'
""" + "".join(f"include '{p}'\n" for p in modules))
    w(os.path.join(root, "build.gradle"), f"""
plugins {{
    id 'com.android.application' version '{AGP}' apply false
    id 'com.android.library' version '{AGP}' apply false
    id 'org.jetbrains.kotlin.android' version '{KOTLIN}' apply false
    id 'org.jetbrains.kotlin.plugin.compose' version '{KOTLIN}' apply false
    id 'com.google.devtools.ksp' version '{KSP}' apply false
    id 'com.google.dagger.hilt.android' version '{HILT}' apply false
}}
""")
    w(os.path.join(root, "gradle.properties"), """
org.gradle.jvmargs=-Xmx4g -XX:+UseParallelGC -Dfile.encoding=UTF-8
org.gradle.parallel=true
org.gradle.caching=false
org.gradle.configuration-cache=false
android.useAndroidX=true
android.nonTransitiveRClass=true
android.builtInKotlin=false
android.newDsl=false
android.uniquePackageNames=false
android.dependency.useConstraints=true
kotlin.code.style=official
""")
    wrap = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wrapper")
    shutil.copytree(os.path.join(wrap, "gradle"), os.path.join(root, "gradle"))
    shutil.copy2(os.path.join(wrap, "gradlew"), root)
    print(f"modules={len(modules)}")


if __name__ == "__main__":
    main()
