<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import { t } from '@ui/i18n.js'
import ArchiveCard from './ArchiveCard.vue'
import MediaIcon from './MediaIcon.vue'
import PosterCard from './PosterCard.vue'
import { get } from './media.js'

const props = defineProps({
  refresh: { type: Number, default: 0 },
})
const emit = defineEmits(['navigate', 'play', 'info', 'archive'])

const CACHE_KEY = 'tpcloud-media-home-v2'
const data = ref(null)
const failed = ref('')
const archive = ref([])

try {
  data.value = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null')
} catch { /* nothing cached yet */ }

async function load() {
  get('/archive').then(r => { archive.value = r.items.slice(0, 20) }).catch(() => {})
  try {
    const fresh = await get('/home')
    data.value = fresh
    failed.value = ''
    try { localStorage.setItem(CACHE_KEY, JSON.stringify(fresh)) } catch { /* quota */ }
  } catch (e) {
    failed.value = e.message
  }
}

onMounted(load)
watch(() => props.refresh, load)

// What to put on first: what was left halfway or, with nothing halfway, the newest film not seen yet.
const first = computed(() => data.value?.resume[0] || data.value?.movies.find(m => !m.played) || data.value?.movies[0])
const halfway = computed(() => first.value === data.value?.resume[0])
const rest = computed(() => data.value.resume.slice(1))
const left = i => [i.episode, i.remaining_min && t(`${i.remaining_min} min left`, `quedan ${i.remaining_min} min`)].filter(Boolean).join(' · ')

const empty = d => d && !archive.value.length && !d.resume.length && !d.movies.length && !d.series.length
</script>

<template>
  <div v-if="!data && failed" class="empty">
    <Icon name="warning" :size="40" class="empty-icon" />
    <h3>{{ t('TPMedia isn’t answering yet', 'TPMedia aún no responde') }}</h3>
    <p>{{ t('It may still be starting. Try again in a moment.', 'Puede que aún esté arrancando. Vuelve a intentarlo en un momento.') }}</p>
    <button type="button" class="btn btn-bordered small" @click="load">{{ t('Retry', 'Reintentar') }}</button>
  </div>

  <div v-else-if="empty(data)" class="empty">
    <Icon name="film" :size="44" class="empty-icon" />
    <h3>{{ t('Nothing to watch yet', 'Aún no hay nada que ver') }}</h3>
    <p>{{ t('Look for a film or a series and ask for it.', 'Busca una película o una serie y pídela.') }}</p>
    <button type="button" class="btn btn-prominent medium" @click="emit('navigate', 'search')">{{ t('Search', 'Buscar') }}</button>
  </div>

  <template v-else-if="data">
    <section v-if="first" class="first">
      <img :key="first.id" :src="first.backdrop" alt="" @error="e => { if (e.target.src !== first.image) e.target.src = first.image }" />
      <div>
        <h1>{{ first.name }}</h1>
        <p>{{ halfway ? left(first) : [first.year, first.runtime_min && `${first.runtime_min} min`].filter(Boolean).join(' · ') }}</p>
        <div class="do">
          <button type="button" class="watch" @click="emit('play', first)"><MediaIcon name="play" :size="19" />{{ halfway ? t('Go on watching', 'Seguir viendo') : t('Watch', 'Ver') }}</button>
          <button v-if="first.kind === 'movie'" type="button" @click="emit('info', first)">{{ t('Details', 'Detalles') }}</button>
        </div>
      </div>
      <i v-if="halfway" class="far" aria-hidden="true"><i :style="{ width: `${Math.min(100, first.progress)}%` }" /></i>
    </section>
    <p v-if="data.stale" class="stale secondary">{{ t('The library isn’t answering: this is what it had last time.', 'La biblioteca no responde: esto es lo que había la última vez.') }}</p>

    <section v-if="rest.length" class="shelf-section">
      <div class="shelf-head"><h2>{{ t('Also halfway', 'También a medias') }}</h2></div>
      <div class="shelf wides">
        <button v-for="i in rest" :key="i.id" type="button" class="wide" @click="emit('play', i)">
          <span class="wide-art">
            <img :src="i.backdrop" :alt="i.name" loading="lazy" decoding="async" @error="e => { if (e.target.src !== i.image) e.target.src = i.image }" />
            <span class="wide-play" aria-hidden="true"><MediaIcon name="play" :size="24" /></span>
            <span class="seen-bar"><i :style="{ width: `${Math.min(100, i.progress)}%` }" /></span>
          </span>
          <span class="poster-name">{{ i.name }}</span>
          <span class="poster-sub">{{ left(i) }}</span>
        </button>
      </div>
    </section>

    <section v-if="data.movies.length" class="shelf-section">
      <div class="shelf-head"><h2>{{ t('Films', 'Películas') }}</h2><button type="button" @click="emit('navigate', 'movies')">{{ t('See all', 'Ver todas') }}</button></div>
      <div class="shelf"><PosterCard v-for="m in data.movies" :key="m.id" :item="m" @play="emit('play', $event)" @info="emit('info', $event)" /></div>
    </section>

    <section v-if="data.series.length" class="shelf-section">
      <div class="shelf-head"><h2>{{ t('Series', 'Series') }}</h2><button type="button" @click="emit('navigate', 'series')">{{ t('See all', 'Ver todas') }}</button></div>
      <div class="shelf"><PosterCard v-for="s in data.series" :key="s.id" :item="s" @play="emit('play', $event)" @info="emit('info', $event)" /></div>
    </section>

    <section v-if="archive.length" class="shelf-section">
      <div class="shelf-head"><h2>{{ t('Archive', 'Archivo') }}</h2><button type="button" @click="emit('navigate', 'archive')">{{ t('See all', 'Ver todo') }}</button></div>
      <div class="shelf"><ArchiveCard v-for="a in archive" :key="a.archive_id" :item="a" @open="emit('archive', $event)" /></div>
    </section>
  </template>
</template>

<style scoped>
/* It fills the top of the panel, edge to edge. */
.first { position: relative; isolation: isolate; display: flex; align-items: flex-end; min-height: clamp(360px, 54vh, 620px); margin: -30px calc(-1 * var(--side)) 32px; padding: 40px var(--side); overflow: hidden; color: #fff; background: #1b1d22; }
.first > img { position: absolute; inset: 0; z-index: -2; width: 100%; height: 100%; object-fit: cover; object-position: center 25%; }
.first::before { content: ""; position: absolute; inset: 0; z-index: -1; background: linear-gradient(transparent 20%, rgba(8, 10, 16, 0.78)); }
.first h1 { max-width: 18ch; font-size: clamp(34px, 4.8vw, 64px); line-height: 1.02; font-weight: 600; letter-spacing: -0.035em; text-wrap: balance; overflow-wrap: anywhere; }
.first p::first-letter, .poster-sub::first-letter { text-transform: uppercase; }
.first p { margin-top: 10px; font-size: 18px; color: rgba(255, 255, 255, 0.9); }
.do { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 22px; }
.do button { display: flex; align-items: center; gap: 9px; height: 48px; padding: 0 22px; border-radius: 999px; font-weight: 600; color: #fff; background: rgba(255, 255, 255, 0.2); -webkit-backdrop-filter: blur(20px); backdrop-filter: blur(20px); }
.do button:hover { background: rgba(255, 255, 255, 0.3); }
.do .watch, .do .watch:hover { padding-left: 18px; color: #14161b; background: #fff; }
.far { position: absolute; inset: auto 0 0; height: 5px; background: rgba(255, 255, 255, 0.28); }
.far i { display: block; height: 100%; background: #fff; }
.stale { margin: -14px 0 24px; }

.wides > * { width: 290px; }
.wide { text-align: left; }
.wide-art { position: relative; display: block; aspect-ratio: 16 / 9; margin-bottom: 9px; border-radius: 16px; overflow: hidden; background: var(--fill-3); }
.wide-art img { display: block; width: 100%; height: 100%; object-fit: cover; }
.wide-play { position: absolute; inset: 0; display: grid; place-items: center; color: #fff; background: rgba(0, 0, 0, 0.34); opacity: 0; transition: opacity 0.18s; }
@media (hover: hover) { .wide:hover .wide-play { opacity: 1; } }

@media (max-width: 767px) {
  .first { min-height: 340px; margin: 0 0 26px; padding: 22px 20px; border-radius: var(--radius-card); }
  .first p { font-size: 16px; margin-top: 7px; }
  .wides > * { width: 230px; }
}
</style>
