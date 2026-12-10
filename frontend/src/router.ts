import { createRouter, createWebHistory } from 'vue-router'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('./views/OverviewView.vue'), meta: { title: 'Overview', nav: '/' } },
    { path: '/romsets/add', component: () => import('./views/AddRomsetView.vue'), meta: { title: 'Add romset', nav: '/' } },
    { path: '/romsets/:id(\\d+)', component: () => import('./views/RomsetView.vue'), meta: { title: 'Romset', nav: '/' } },
    { path: '/games/:id(\\d+)', component: () => import('./views/GameView.vue'), meta: { title: 'Game', nav: '/' } },
    { path: '/search', component: () => import('./views/SearchView.vue'), meta: { title: 'Search' } },
    { path: '/import', component: () => import('./views/ImportView.vue'), meta: { title: 'Import', nav: '/import' } },
    { path: '/unmatched', component: () => import('./views/UnmatchedView.vue'), meta: { title: 'Unmatched', nav: '/unmatched' } },
    { path: '/patches', component: () => import('./views/PatchesView.vue'), meta: { title: 'Patches', nav: '/patches' } },
    { path: '/collections', component: () => import('./views/CollectionsView.vue'), meta: { title: 'Collections', nav: '/collections' } },
    { path: '/collections/:id(\\d+)', component: () => import('./views/CollectionView.vue'), meta: { title: 'Collection', nav: '/collections' } },
    { path: '/export', component: () => import('./views/ExportView.vue'), meta: { title: 'Export', nav: '/export' } },
    { path: '/sync', component: () => import('./views/SyncView.vue'), meta: { title: 'Sync', nav: '/sync' } },
    { path: '/stats', component: () => import('./views/StatsView.vue'), meta: { title: 'Stats', nav: '/stats' } },
    { path: '/activity', component: () => import('./views/ActivityView.vue'), meta: { title: 'Activity', nav: '/activity' } },
    { path: '/settings', component: () => import('./views/SettingsView.vue'), meta: { title: 'Settings', nav: '/settings' } },
    { path: '/system', component: () => import('./views/SystemView.vue'), meta: { title: 'System', nav: '/system' } },
    { path: '/login', component: () => import('./views/LoginView.vue'), meta: { title: 'Log in', bare: true } },
    { path: '/:pathMatch(.*)*', component: () => import('./views/NotFoundView.vue'), meta: { title: 'Not found' } },
  ],
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · romArr` : 'romArr'
})
