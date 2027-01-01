<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { t } from '@ui/i18n.js'
import ArchiveCard from './ArchiveCard.vue'
import { get } from './media.js'

const props = defineProps({ refresh: { type: Number, default: 0 } })
const emit = defineEmits(['open', 'search'])

const items = ref(null)
const failed = ref('')
const show = ref('all')
const sort = ref('recent')

async function load() {
  try {
    items.value = (await get('/archive')).items
    failed.value = ''
  } catch (e) {
    failed.value = e.message
  }
}
onMounted(load)
watch(() => props.refresh, load)

const tests = {
  all: () => true,
  watched: i => i.status === 'watched',
  watching: i => i.status === 'watching' || i.position_min > 0,
  saved: i => i.status === 'saved',
  unrated: i => i.status === 'watched' && !i.my_rating,
}
const filters = computed(() => [
  { id: 'all', label: t('All', 'Todo') },
  { id: 'watched', label: t('Watched', 'Vistas') },
  { id: 'watching', label: t('Halfway', 'A medias') },
  { id: 'saved', label: t('Not watched', 'Sin ver') },
  { id: 'unrated', label: t('Not rated', 'Sin nota') },
].map(f => ({ ...f, count: (items.value || []).filter(tests[f.id]).length })).filter(f => f.id === 'all' || f.count))

const pick = id => {
  const out = (items.value || []).filter(tests[id])
  if (sort.value === 'rating') out.sort((a, b) => (b.my_rating || 0) - (a.my_rating || 0))
  else if (sort.value === 'title') out.sort((a, b) => a.name.localeCompare(b.name))
  return out
}
// With everything showing, a row for each state that slides sideways; one state alone fills the page.
const rows = computed(() => filters.value.filter(f => ['watching', 'watched', 'saved'].includes(f.id))
  .sort((a, b) => (b.id === 'watching') - (a.id === 'watching')).map(f => ({ ...f, items: pick(f.id) })))
watch(filters, list => { if (!list.some(f => f.id === show.value)) show.value = 'all' })
</script>

<template>
  <header class="view-head">
    <div>
      <h1>{{ t('Archive', 'Archivo') }} <small v-if="items?.length">{{ items.length }}</small></h1>
      <p>{{ t('Everything you’ve seen, with your ratings, on the disk or not.', 'Todo lo que has visto, con tus notas, esté o no en el disco.') }}</p>
    </div>
    <div v-if="items?.length" class="picks">
      <button type="button" :class="{ on: sort === 'recent' }" @click="sort = 'recent'">{{ t('Newest', 'Recientes') }}</button>
      <button type="button" :class="{ on: sort === 'rating' }" @click="sort = 'rating'">{{ t('Best rated', 'Mejor nota') }}</button>
      <button type="button" :class="{ on: sort === 'title' }" @click="sort = 'title'">A–Z</button>
    </div>
  </header>

  <div v-if="filters.length > 1" class="chips">
    <button v-for="f in filters" :key="f.id" type="button" class="chip" :class="{ on: show === f.id }" @click="show = f.id">
      {{ f.label }} <small>{{ f.count }}</small>
    </button>
  </div>

  <div v-if="!items && failed" class="empty">
    <Icon name="warning" :size="40" class="empty-icon" />
    <h3>{{ t('Couldn’t load the archive', 'No se pudo cargar el archivo') }}</h3>
    <p>{{ failed }}</p>
    <button type="button" class="btn btn-bordered small" @click="load">{{ t('Retry', 'Reintentar') }}</button>
  </div>
  <div v-else-if="!items" class="center-spin"><Spinner :size="24" /></div>
  <div v-else-if="!items.length" class="empty">
    <Icon name="tray" :size="44" class="empty-icon" />
    <h3>{{ t('Nothing here yet', 'Aún no hay nada') }}</h3>
    <p>{{ t('What you watch is kept here by itself. You can also search for a film you’ve already seen and rate it.', 'Lo que veas se guarda aquí solo. También puedes buscar una película que ya hayas visto y ponerle nota.') }}</p>
    <button type="button" class="btn btn-prominent medium" @click="emit('search')">{{ t('Search', 'Buscar') }}</button>
  </div>
  <template v-else-if="show === 'all'">
    <section v-for="r in rows" :key="r.id" class="shelf-section">
      <div class="shelf-head"><h2>{{ r.label }}</h2><button type="button" @click="show = r.id">{{ t('See all', 'Ver todas') }}</button></div>
      <div class="shelf small"><ArchiveCard v-for="i in r.items" :key="i.archive_id" :item="i" @open="emit('open', $event)" /></div>
    </section>
  </template>
  <div v-else class="posters small">
    <ArchiveCard v-for="i in pick(show)" :key="i.archive_id" :item="i" @open="emit('open', $event)" />
  </div>
</template>

<style scoped>
/* Smaller than the library's: here there are many, and they're to look back at. */
.shelf.small { gap: 14px; }
.shelf.small > * { width: 124px; }
.posters.small { grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 22px 14px; }
@media (max-width: 767px) { .shelf.small > * { width: 104px; } .posters.small { grid-template-columns: repeat(auto-fill, minmax(92px, 1fr)); gap: 18px 10px; } }
</style>
