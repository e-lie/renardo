<script lang="ts">
  import { useI18nStore } from '../../store/i18n/I18n.store'
  import { useInitializationStore } from '../../store/initialization/Initialization.store'

  let {
    isOpen = false,
    onclose
  }: {
    isOpen?: boolean
    onclose?: () => void
  } = $props()

  const { getters: i18nGetters } = useI18nStore()
  const { translate } = i18nGetters

  const { actions, getters } = useInitializationStore()
  const {
    samplesInitialized,
    sccodeInitialized,
    downloading,
    downloadComplete,
    downloadError,
    initLogs
  } = getters

  let samplesChecked = $state(true)
  let sccodeChecked = $state(true)

  const anyPackSelected = $derived(
    (!$samplesInitialized && samplesChecked) || (!$sccodeInitialized && sccodeChecked)
  )

  const progress = $derived.by(() => {
    const logs = $initLogs
    for (let i = logs.length - 1; i >= 0; i--) {
      const match = logs[i].message.match(/Overall Progress:\s*(\d+)\/(\d+)/)
      if (match) {
        const completed = Number(match[1])
        const total = Number(match[2])
        if (total > 0) {
          return {
            percent: Math.round((completed / total) * 100),
            message: logs[i].message
          }
        }
      }
    }
    return {
      percent: null as number | null,
      message: logs.length > 0 ? logs[logs.length - 1].message : ''
    }
  })

  // Refresh the resource status once a download finishes (restart message state).
  $effect(() => {
    if (isOpen && $downloadComplete) {
      actions.checkStatus()
    }
  })

  async function handleDownload() {
    await actions.downloadMissing(
      !$samplesInitialized && samplesChecked,
      !$sccodeInitialized && sccodeChecked
    )
  }

  function handleLater() {
    actions.dismissSuggestionForSession()
    onclose?.()
  }

  async function handleDisable() {
    await actions.disableSuggestion()
    onclose?.()
  }

  function handleClose() {
    if ($downloading) return
    onclose?.()
  }
</script>

{#if isOpen}
  <div
    class="fixed bottom-4 right-4 z-50 w-96 max-w-[calc(100vw-2rem)] rounded-lg border border-surface-300 dark:border-surface-700 bg-surface-100 dark:bg-surface-800 p-4 shadow-xl space-y-3"
    role="dialog"
    aria-label={$translate('foxdotSuggestion.title')}
  >
    <div class="flex justify-between items-start gap-2">
      <h3 class="font-semibold text-surface-900 dark:text-surface-50">
        {$translate('foxdotSuggestion.title')}
      </h3>
      {#if !$downloading && !$downloadComplete && !$downloadError}
        <button
          class="btn variant-ghost w-8 h-8 p-0 rounded-full"
          onclick={handleClose}
          aria-label={$translate('close')}
        >
          ✕
        </button>
      {/if}
    </div>

    {#if $downloadComplete}
      <p class="text-sm text-surface-700 dark:text-surface-300">
        {$translate('foxdotSuggestion.restart')}
      </p>
      <div class="flex justify-end">
        <button class="btn variant-filled-primary" onclick={handleClose}>
          {$translate('close')}
        </button>
      </div>
    {:else if $downloadError}
      <div class="alert variant-filled-error text-sm" role="alert">
        {$translate('foxdotSuggestion.error')}
        <span class="block mt-1 text-xs opacity-80">{$downloadError}</span>
      </div>
      <div class="flex justify-end gap-2">
        <button class="btn variant-ghost" onclick={handleClose}>
          {$translate('close')}
        </button>
        <button class="btn variant-filled-primary" onclick={handleDownload}>
          {$translate('foxdotSuggestion.retry')}
        </button>
      </div>
    {:else if $downloading}
      <p class="text-sm text-surface-700 dark:text-surface-300">
        {$translate('foxdotSuggestion.downloading')}
      </p>
      <div class="h-2 w-full overflow-hidden rounded bg-surface-300 dark:bg-surface-700">
        <div
          class="h-full bg-primary-500 transition-all"
          style="width: {progress.percent ?? 0}%"
        ></div>
      </div>
      {#if progress.message}
        <p class="truncate text-xs opacity-60" title={progress.message}>{progress.message}</p>
      {/if}
    {:else}
      <p class="text-sm text-surface-700 dark:text-surface-300">
        {$translate('foxdotSuggestion.body')}
      </p>

      <div class="space-y-2 text-sm">
        {#if !$samplesInitialized}
          <label class="flex items-center gap-2">
            <input type="checkbox" class="checkbox" bind:checked={samplesChecked} />
            <span>{$translate('foxdotSuggestion.samples')}</span>
          </label>
        {/if}
        {#if !$sccodeInitialized}
          <label class="flex items-center gap-2">
            <input type="checkbox" class="checkbox" bind:checked={sccodeChecked} />
            <span>{$translate('foxdotSuggestion.synthdefs')}</span>
          </label>
        {/if}
      </div>

      <div class="flex flex-wrap justify-end gap-2 pt-1">
        <button class="btn variant-ghost" onclick={handleLater}>
          {$translate('foxdotSuggestion.later')}
        </button>
        <button class="btn variant-ghost" onclick={handleDisable}>
          {$translate('foxdotSuggestion.never')}
        </button>
        <button
          class="btn variant-filled-primary"
          onclick={handleDownload}
          disabled={!anyPackSelected}
        >
          {$translate('foxdotSuggestion.download')}
        </button>
      </div>
    {/if}
  </div>
{/if}
