<script lang="ts">
  import LayoutView from './views/Layout.view.svelte';
  import UserDirPickerModal from './components/shared/UserDirPickerModal.component.svelte';
  import FoxdotResourcesSuggestion from './components/shared/FoxdotResourcesSuggestion.component.svelte';
  import { onMount, onDestroy } from 'svelte';
  import { get } from 'svelte/store';
  import { useAppStore } from './store/root/Root.store';
  import { useConsoleStore } from './store/console/Console.store';
  import { useInitializationStore } from './store/initialization/Initialization.store';
  import { loadFromBackend, startAutoSave } from './services/frontend-state.service';

  const appStore = useAppStore();
  const consoleStore = useConsoleStore();
  const initStore = useInitializationStore();

  const { getters: initGetters } = initStore;
  const { userDirConfigured, shouldSuggestFoxdotResources } = initGetters;

  const SUGGESTION_DELAY_MS = 5 * 60 * 1000;

  let showUserDirPicker = $state(false);
  let showSuggestion = $state(false);
  let suggestionTimer: ReturnType<typeof setTimeout> | undefined;

  let websocketSyncUnsubscribe: (() => void) | undefined;
  let stopAutoSave: (() => void) | undefined;

  function scheduleSuggestion() {
    clearTimeout(suggestionTimer);
    suggestionTimer = undefined;
    if (!get(shouldSuggestFoxdotResources)) return;
    suggestionTimer = setTimeout(() => {
      suggestionTimer = undefined;
      if (get(shouldSuggestFoxdotResources)) showSuggestion = true;
    }, SUGGESTION_DELAY_MS);
  }

  onMount(async () => {
    appStore.webSocketBackendStore.actions.connect();

    if (consoleStore.syncWithWebSocket) {
      websocketSyncUnsubscribe = consoleStore.syncWithWebSocket(appStore.webSocketBackendStore);
    }

    initStore.actions.subscribeToWebSocket(appStore.webSocketBackendStore);

    // Charger l'état frontend depuis le backend (override localStorage si présent)
    await loadFromBackend();
    stopAutoSave = startAutoSave();

    await initStore.actions.checkStatus();

    if (!$userDirConfigured) {
      showUserDirPicker = true;
    } else {
      scheduleSuggestion();
    }
  });

  onDestroy(() => {
    clearTimeout(suggestionTimer);
    if (websocketSyncUnsubscribe) {
      websocketSyncUnsubscribe();
    }
    if (stopAutoSave) {
      stopAutoSave();
    }
    appStore.webSocketBackendStore.actions.disconnect();
  });

  async function onUserDirConfigured() {
    showUserDirPicker = false;
    await initStore.actions.checkStatus();
    scheduleSuggestion();
  }
</script>

<LayoutView />

<UserDirPickerModal
  isOpen={showUserDirPicker}
  onconfigured={onUserDirConfigured}
/>

<FoxdotResourcesSuggestion
  isOpen={showSuggestion}
  onclose={() => { showSuggestion = false; }}
/>
