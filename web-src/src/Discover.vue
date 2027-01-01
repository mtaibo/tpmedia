<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Segmented from '@ui/Segmented.vue'
import Spinner from '@ui/Spinner.vue'
import { toast } from '@ui/dialog.js'
import { locale, t } from '@ui/i18n.js'
import MediaIcon from './MediaIcon.vue'
import DiscoverSheet from './DiscoverSheet.vue'
import { get } from './media.js'

const props = defineProps({ status: { type: Object, default: null } })
const emit = defineEmits(['play', 'info', 'open-settings', 'requested', 'archived'])

const mode = ref(props.status?.discover?.default_mode || 'catalog') // catalog | indexers
const kind = ref('movie') // movie | series
const genre = ref('')
const minRating = ref(0)
const decade = ref('')
const page = ref(1)

const data = ref(null)
const items = ref([])
const loading = ref(false)
const loadingMore = ref(false)
const picking = ref(false)
const picked = ref(null)
const surpriseMode = ref(false)
let seq = 0

const isEs = computed(() => locale().startsWith('es'))

const modeOptions = computed(() => [
  { value: 'catalog', label: t('Full catalog', 'Catálogo completo') },
  { value: 'indexers', label: t('Ready to download', 'Listo para descargar') },
])

const decades = computed(() => [
  { value: '', label: t('Any era', 'Cualquier época') },
  { value: '2020', label: '2020s' },
  { value: '2010', label: '2010s' },
  { value: '2000', label: '2000s' },
  { value: '1990', label: '90s' },
  { value: 'classic', label: t('Classics', 'Clásicos') },
])

const isFiltered = computed(() => Boolean(genre.value || minRating.value > 0 || decade.value))

function buildQuery(p = 1) {
  const q = new URLSearchParams({
    mode: mode.value,
    kind: kind.value,
    page: String(p),
  })
  if (genre.value) q.set('genre', genre.value)
  if (minRating.value > 0) q.set('min_rating', String(minRating.value))
  if (decade.value) q.set('decade', decade.value)
  return q.toString()
}

async function load(append = false) {
  const mine = ++seq
  if (append) loadingMore.value = true
  else loading.value = true
  try {
    const res = await get(`/discover?${buildQuery(append ? page.value : 1)}`)
    if (mine !== seq) return
    data.value = res
    if (append) {
      const seen = new Set(items.value.map(x => `${x.kind}:${x.tmdb_id || x.tvdb_id || x.title}`))
      const extra = (res.items || []).filter(x => !seen.has(`${x.kind}:${x.tmdb_id || x.tvdb_id || x.title}`))
      items.value = [...items.value, ...extra]
    } else {
      page.value = 1
      items.value = res.items || []
    }
  } catch (e) {
    if (mine === seq) toast(e.message, 'warning')
  } finally {
    if (mine === seq) {
      loading.value = false
      loadingMore.value = false
    }
  }
}

async function loadMore() {
  if (loadingMore.value || !data.value?.has_more) return
  page.value++
  await load(true)
}

async function surprise() {
  if (picking.value) return
  picking.value = true
  try {
    const res = await get(`/discover/pick?${buildQuery(1)}`)
    if (!res?.item) {
      toast(t('No recommendations match these filters.', 'No hay recomendaciones con estos filtros.'), 'warning')
      return
    }
    surpriseMode.value = true
    picked.value = res.item
  } catch (e) {
    toast(e.message, 'warning')
  } finally {
    picking.value = false
  }
}

function openCard(item) {
  surpriseMode.value = false
  picked.value = item
}

function clearFilters() {
  genre.value = ''
  minRating.value = 0
  decade.value = ''
}

watch([mode, kind, genre, minRating, decade], () => {
  load(false)
})

watch(() => props.status?.discover?.default_mode, def => {
  if (def && !data.value) mode.value = def
})

onMounted(() => load(false))

const cardBadge = item => {
  if (item.state === 'available') return { text: t('In library', 'En biblioteca'), cls: 'available' }
  if (item.state === 'downloading') return { text: t('Downloading', 'Descargando'), cls: 'downloading' }
  if (item.state === 'requested') return { text: t('Requested', 'Pedida'), cls: 'requested' }
  if (item.indexer?.available) return { text: [t('Ready', 'Lista'), item.indexer.best_quality].filter(Boolean).join(' · '), cls: '' }
  return null
}
</script>

<template>
  <header class="view-head">
    <div>
      <h1>{{ t('Explore', 'Explorar') }}</h1>
      <p>{{ mode === 'indexers' ? t('Only what can be downloaded right now.', 'Solo lo que se puede descargar ahora mismo.') : t('Ideas of every kind. If one appeals to you, ask for it.', 'Ideas de todo tipo. Si alguna te apetece, pídela.') }}</p>
    </div>
    <button type="button" class="btn btn-prominent" :disabled="picking" @click="surprise">
      <Spinner v-if="picking" :size="18" style="color: inherit" /><MediaIcon v-else name="sparkles" :size="20" />{{ t('What do I watch tonight?', '¿Qué veo hoy?') }}
    </button>
  </header>

  <div class="toolbar">
    <div class="mode-seg">
      <Segmented v-model="mode" :options="modeOptions" />
    </div>

    <div class="filters">
      <div class="picks">
        <button type="button" :class="{ on: kind === 'movie' }" @click="kind = 'movie'; genre = ''">{{ t('Films', 'Películas') }}</button>
        <button type="button" :class="{ on: kind === 'series' }" @click="kind = 'series'; genre = ''">{{ t('Series', 'Series') }}</button>
      </div>

      <div class="picks">
        <button type="button" :class="{ on: minRating === 0 }" @click="minRating = 0">{{ t('Any ★', 'Todas') }}</button>
        <button type="button" :class="{ on: minRating === 7 }" @click="minRating = 7">7+ ★</button>
        <button type="button" :class="{ on: minRating === 8 }" @click="minRating = 8">8+ ★</button>
      </div>

      <select v-model="decade" class="era-select" :aria-label="t('Era', 'Época')">
        <option v-for="d in decades" :key="d.value" :value="d.value">{{ d.label }}</option>
      </select>

      <button v-if="isFiltered" type="button" class="clear-filters" @click="clearFilters">
        {{ t('Clear', 'Limpiar') }}
      </button>
    </div>
  </div>

  <!-- Genre chips -->
  <div v-if="data?.genres?.length" class="chips">
    <button type="button" class="chip" :class="{ on: !genre }" @click="genre = ''">
      {{ t('All genres', 'Todos los géneros') }}
    </button>
    <button
      v-for="g in data.genres"
      :key="g.id"
      type="button"
      class="chip"
      :class="{ on: genre === String(g.id) }"
      @click="genre = genre === String(g.id) ? '' : String(g.id)"
    >
      {{ isEs ? g.es : g.en }}
    </button>
  </div>

  <!-- Gentle TMDB setup banner when no key yet -->
  <div v-if="data && !data.has_tmdb" class="tmdb-tip">
    <Icon name="info" :size="16" class="tip-ico" />
    <span>
      {{ t('With a free TMDB key there are more ideas, series too, and you see which platform has each one.', 'Con una clave gratuita de TMDB hay más ideas, también de series, y ves en qué plataforma está cada una.') }}
    </span>
    <button type="button" class="tip-btn" @click="emit('open-settings')">{{ t('Add key', 'Añadir clave') }}</button>
  </div>

  <!-- Loading state -->
  <div v-if="loading && !data" class="center-spin"><Spinner :size="26" /></div>

  <!-- No indexers configured while in indexers mode -->
  <div v-else-if="mode === 'indexers' && data?.indexers_count === 0" class="empty">
    <Icon name="warning" :size="40" class="empty-icon" />
    <h3>{{ t('No indexers configured yet', 'Aún no hay indexadores configurados') }}</h3>
    <p>{{ t('Add your indexers in Settings → Advanced → Prowlarr, or switch to Full catalog to browse recommendations anyway.', 'Añade tus indexadores en Ajustes → Avanzado → Prowlarr, o cambia a Catálogo completo para explorar recomendaciones igualmente.') }}</p>
    <div class="empty-actions">
      <button type="button" class="btn btn-prominent small" @click="mode = 'catalog'">{{ t('Full catalog', 'Catálogo completo') }}</button>
      <button v-if="status?.admin" type="button" class="btn btn-bordered small" @click="emit('open-settings')">{{ t('Settings', 'Ajustes') }}</button>
    </div>
  </div>

  <!-- Filtered grid view -->
  <template v-else-if="isFiltered">
    <div v-if="loading" class="center-spin"><Spinner :size="24" /></div>
    <div v-else-if="!items.length" class="empty">
      <Icon name="magnifyingglass" :size="38" class="empty-icon" />
      <h3>{{ t('No titles match these filters', 'No hay títulos con estos filtros') }}</h3>
      <button type="button" class="btn btn-bordered small" @click="clearFilters">{{ t('Clear filters', 'Quitar filtros') }}</button>
    </div>
    <template v-else>
      <div class="posters">
        <div
          v-for="item in items"
          :key="`${item.kind}-${item.tmdb_id || item.tvdb_id || item.title}`"
          class="disc-card"
          role="button"
          tabindex="0"
          @click="openCard(item)"
          @keydown.enter.prevent="openCard(item)"
        >
          <div class="art">
            <img v-if="item.poster" :src="item.poster" :alt="item.title" loading="lazy" decoding="async" />
            <Icon v-else name="film" :size="30" />
            <span v-if="cardBadge(item)" class="on-art state" :class="cardBadge(item).cls">{{ cardBadge(item).text }}</span>
          </div>
          <span class="poster-name">{{ item.title }}</span>
          <span class="poster-sub">{{ [item.year, item.genres?.[0], item.rating && `★ ${item.rating}`].filter(Boolean).join(' · ') }}</span>
        </div>
      </div>

      <div v-if="data?.has_more" class="more-row">
        <button type="button" class="btn btn-bordered medium" :disabled="loadingMore" @click="loadMore">
          <Spinner v-if="loadingMore" :size="16" /> {{ t('Load more', 'Cargar más') }}
        </button>
      </div>
    </template>
  </template>

  <!-- Curated Netflix-style shelves -->
  <template v-else-if="data">
    <div v-if="!data.shelves?.length" class="empty">
      <MediaIcon name="compass" :size="42" class="empty-icon" />
      <h3>{{ mode === 'indexers' ? t('No releases found in your indexers yet', 'Aún no hay resultados en tus indexadores') : t('Nothing to recommend yet', 'Aún no hay recomendaciones') }}</h3>
      <p v-if="!data.has_tmdb && kind === 'series'">
        {{ t('Add a free TMDB key in Settings to browse full series recommendations.', 'Añade una clave gratuita de TMDB en Ajustes para explorar recomendaciones de series.') }}
      </p>
      <button v-if="mode === 'indexers'" type="button" class="btn btn-bordered small" @click="mode = 'catalog'">
        {{ t('Switch to Full catalog', 'Ver Catálogo completo') }}
      </button>
    </div>

    <section v-for="shelf in data.shelves" :key="shelf.id" class="shelf-section">
      <div class="shelf-head">
        <h2>{{ isEs ? shelf.title_es : shelf.title_en }}</h2>
      </div>
      <div class="shelf">
        <div
          v-for="item in shelf.items"
          :key="`${shelf.id}-${item.tmdb_id || item.tvdb_id || item.title}`"
          class="disc-card"
          role="button"
          tabindex="0"
          @click="openCard(item)"
          @keydown.enter.prevent="openCard(item)"
        >
          <div class="art">
            <img v-if="item.poster" :src="item.poster" :alt="item.title" loading="lazy" decoding="async" />
            <Icon v-else name="film" :size="30" />
            <span v-if="cardBadge(item)" class="on-art state" :class="cardBadge(item).cls">{{ cardBadge(item).text }}</span>
          </div>
          <span class="poster-name">{{ item.title }}</span>
          <span class="poster-sub">{{ [item.year, item.genres?.[0], item.rating && `★ ${item.rating}`].filter(Boolean).join(' · ') }}</span>
        </div>
      </div>
    </section>
  </template>

  <DiscoverSheet
    :item="picked"
    :surprise-mode="surpriseMode"
    @close="picked = null"
    @play="emit('play', $event)"
    @info="emit('info', $event)"
    @requested="emit('requested', $event)"
    @archived="emit('archived')"
    @another="surprise"
    @open-settings="emit('open-settings')"
  />
</template>

<style scoped>
.toolbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
.mode-seg { width: min(400px, 100%); }
.filters { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
.era-select { height: 40px; padding: 0 16px; border: 0; border-radius: 999px; background-color: var(--fill-3); color: var(--label); font-size: 15px; font-weight: 500; cursor: pointer; }
.clear-filters { padding: 8px 10px; font-size: 15px; font-weight: 600; color: var(--accent); }
.tmdb-tip { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-bottom: 28px; padding: 16px 20px; border-radius: 20px; font-size: 15px; background: var(--fill-4); color: var(--label-2); }
.tip-ico { flex-shrink: 0; color: var(--accent); }
.tmdb-tip span { flex: 1; min-width: 220px; }
.tip-btn { font-weight: 600; white-space: nowrap; color: var(--accent); }
.empty-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; }
.state { left: 8px; bottom: 8px; }
.state.available { background: #2c7d42; }
.state.downloading { background: #2457d6; }
.more-row { display: flex; justify-content: center; margin-top: 30px; }
</style>
