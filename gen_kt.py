"""Write a fixed Kotlin source set (same bytes on every runner) for the compile benchmark.

argv: out_dir file_count
"""
import os
import sys

out, count = sys.argv[1], int(sys.argv[2])
os.makedirs(out, exist_ok=True)

TEMPLATE = """package bench.p{i}

import bench.p{prev}.Model{prev}

data class Item{i}(val id: Int, val name: String, val tags: List<String>, val price: Long)

sealed interface Event{i} {{
    data class Added(val item: Item{i}) : Event{i}
    data class Removed(val id: Int) : Event{i}
    object Cleared : Event{i}
}}

class Model{i}(private val seed: Int) {{
    private val items = mutableMapOf<Int, Item{i}>()

    fun <T : Comparable<T>> sortedBy(selector: (Item{i}) -> T): List<Item{i}> =
        items.values.sortedBy(selector)

    fun apply(event: Event{i}): Int = when (event) {{
        is Event{i}.Added -> {{ items[event.item.id] = event.item; items.size }}
        is Event{i}.Removed -> {{ items.remove(event.id); items.size }}
        Event{i}.Cleared -> {{ items.clear(); 0 }}
    }}

    fun report(): String = buildString {{
        items.values
            .filter {{ it.price > seed }}
            .groupBy {{ it.tags.firstOrNull() ?: "none" }}
            .mapValues {{ (_, v) -> v.sumOf {{ it.price }} }}
            .forEach {{ (k, v) -> append(k).append('=').append(v).append(';') }}
    }}

    fun chain(other: Model{prev}?): Int = (other?.hashCode() ?: seed) xor items.size
}}

fun Item{i}.discounted(percent: Int): Item{i} = copy(price = price * (100 - percent) / 100)

inline fun <reified T> Model{i}.tagged(tag: String, crossinline f: (Item{i}) -> T): List<T> =
    sortedBy {{ it.id }}.filter {{ tag in it.tags }}.map {{ f(it) }}

object Registry{i} {{
    val models: Map<String, Model{i}> = (1..20).associate {{ "m$it" to Model{i}(it) }}
    fun total(): Int = models.values.sumOf {{ m ->
        (1..10).fold(0) {{ acc, n -> acc + m.apply(Event{i}.Added(Item{i}(n, "n$n", listOf("t${{n % 3}}"), n * 7L))) }}
    }}
}}
"""

for i in range(count):
    prev = (i - 1) % count
    with open(os.path.join(out, f"F{i}.kt"), "w") as f:
        f.write(TEMPLATE.format(i=i, prev=prev))
