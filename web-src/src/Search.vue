<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { toast } from '@ui/dialog.js'
import { t } from '@ui/i18n.js'
import DiscoverSheet from './DiscoverSheet.vue'
import { get } from './media.js'

defineProps({ status: { type: Object, default: null } })
const emit = defineEmits(['play', 'info', 'open-settings', 'requested', 'archived'])

const q = ref(sessionStorage.getItem('media-q') || '')
const kindFilter = ref('all') // all | movie | series
const results = ref([])
const searching = ref(false)
const picked = ref(null)
const field = ref(null)
let timer = null
let seq = 0

async function run() {
  const term = q.value.trim()
  sessionStorage.setItem('media-q', term)
  if (term.length < 2) { results.value = []; return }
  const mine = ++seq
  searching.value = true
  try {
    const r = await get(`/search?q=${encodeURIComponent(term)}`)
    if (mine === seq) results.value = r.results
  } catch (e) {
    if (mine === seq) toast(e.message, 'warning')
  } finally {
    if (mine === seq) searching.value = false
  }
}
watch(q, () => { clearTimeout(timer); timer = setTimeout(run, 380) })
onMounted(() => { field.value?.focus(); if (q.value) run() })

const shown = computed(() => (
  kindFilter.value === 'all' ? results.value : results.value.filter(r => r.kind === kindFilter.value)
))

const label = r => ({
  available: t('In library', 'En tu biblioteca'),
  downloading: t('Downloading', 'Descargando'),
  requested: t('Requested', 'Pedida'),
}[r.state] || '')
</script>

<template>

  <div class="search-row">
    <div class="search-bar">
      <Icon name="magnifyingglass" :size="23" />
      <input
        ref="field"
        v-model="q"
        type="search"
        :placeholder="t('What do you feel like watching?', '¿Qué te apetece ver?')"
        autocomplete="off"
        enterkeyhint="search"
        @keydown.enter="run"
      />
      <Spinner v-if="searching" :size="20" />
      <button v-else-if="q" type="button" class="clear-btn" :aria-label="t('Clear', 'Limpiar')" @click="q = ''">
        <Icon name="xmark" :size="18" :weight="2.1" />
      </button>
    </div>

    <div v-if="results.length" class="picks">
      <button type="button" :class="{ on: kindFilter === 'all' }" @click="kindFilter = 'all'">{{ t('All', 'Todo') }}</button>
      <button type="button" :class="{ on: kindFilter === 'movie' }" @click="kindFilter = 'movie'">{{ t('Films', 'Películas') }}</button>
      <button type="button" :class="{ on: kindFilter === 'series' }" @click="kindFilter = 'series'">{{ t('Series', 'Series') }}</button>
    </div>
  </div>

  <p v-if="status && status.admin && status.indexers === 0" class="warning">
    <Icon name="warning" :size="19" />
    <span>{{ t('No indexers configured yet: requested titles won’t download until you add one in Settings → Advanced.', 'Aún no hay indexadores configurados: lo que pidas no se descargará hasta añadir alguno en Ajustes → Avanzado.') }}</span>
    <button type="button" class="link-btn" @click="emit('open-settings')">{{ t('Go to Settings', 'Ir a Ajustes') }}</button>
  </p>

  <div v-if="shown.length" class="posters">
    <div
      v-for="r in shown"
      :key="r.kind + r.id"
      class="disc-card"
      role="button"
      tabindex="0"
      @click="picked = r"
      @keydown.enter.prevent="picked = r"
    >
      <div class="art">
        <img v-if="r.poster" :src="r.poster" :alt="r.title" loading="lazy" decoding="async" />
        <Icon v-else name="film" :size="32" />
        <span v-if="r.state" class="on-art state" :class="r.state">{{ label(r) }}</span>
      </div>
      <span class="poster-name">{{ r.title }}</span>
      <span class="poster-sub">{{ [r.year, r.kind === 'movie' ? t('Film', 'Película') : t('Series', 'Serie'), r.rating && `★ ${r.rating}`].filter(Boolean).join(' · ') }}</span>
    </div>
  </div>

  <div v-else-if="q.trim().length >= 2 && !searching" class="empty">
    <Icon name="magnifyingglass" :size="40" class="empty-icon" />
    <h3>{{ t('Nothing found', 'Nada encontrado') }}</h3>
  </div>

  <div v-else-if="!q.trim()" class="empty">
    <Icon name="magnifyingglass" :size="42" class="empty-icon" />
    <h3>{{ t('Find something to watch', 'Busca algo para ver') }}</h3>
    <p>{{ t('Any film or series: if it isn’t here yet, you ask for it and it comes by itself.', 'Cualquier película o serie: si aún no está aquí, la pides y llega sola.') }}</p>
  </div>

  <DiscoverSheet
    :item="picked"
    @close="picked = null"
    @play="emit('play', $event)"
    @info="emit('info', $event)"
    @requested="emit('requested', $event)"
    @archived="emit('archived')"
    @open-settings="emit('open-settings')"
  />
</template>

<style scoped>
.search-row { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-bottom: 26px; }
.search-bar { flex: 1 1 320px; display: flex; align-items: center; gap: 14px; height: 64px; padding: 0 14px 0 24px; border-radius: 999px; background: var(--fill-3); color: var(--label-2); }
.search-bar .icon { flex-shrink: 0; }
.search-bar input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font-size: 21px !important; letter-spacing: -0.012em; color: var(--label); }
.search-bar input::placeholder { color: var(--label-3); }
.search-bar input::-webkit-search-cancel-button { display: none; }
.search-bar .spinner { margin-right: 10px; }
.clear-btn { display: grid; place-items: center; width: 40px; height: 40px; border-radius: 50%; }
.clear-btn:hover { background: var(--fill-3); color: var(--label); }
.warning { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 24px; padding: 14px 18px; border-radius: 18px; font-size: 15px; background: color-mix(in srgb, var(--orange) 12%, transparent); }
.warning > span { flex: 1; min-width: 220px; }
.warning .icon { color: var(--orange); }
.link-btn { font-weight: 600; color: var(--accent); }
.state { left: 8px; bottom: 8px; }
.state.available { background: #2c7d42; }
.state.downloading { background: #2457d6; }
@media (max-width: 767px) { .search-row { margin-bottom: 20px; } .search-bar { height: 56px; padding-left: 20px; } .search-bar input { font-size: 18px !important; } }
</style>
