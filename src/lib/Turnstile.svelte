<script lang="ts" module>
  // Cloudflare Turnstile bot check for public forms. The script is loaded once,
  // on first use, so visitors who never open a form never contact Cloudflare's
  // challenge host. Tokens are single-use: the parent calls reset() after a
  // failed submit to get a fresh one.
  interface TurnstileApi {
    render(el: HTMLElement, opts: Record<string, unknown>): string;
    reset(id: string): void;
    remove(id: string): void;
  }
  declare global {
    interface Window {
      turnstile?: TurnstileApi;
    }
  }

  const SRC = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  let loading: Promise<TurnstileApi> | null = null;

  function loadTurnstile(): Promise<TurnstileApi> {
    if (window.turnstile) return Promise.resolve(window.turnstile);
    if (loading) return loading;
    loading = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = SRC;
      s.async = true;
      s.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error('no turnstile')));
      s.onerror = () => {
        loading = null;
        reject(new Error('turnstile failed to load'));
      };
      document.head.appendChild(s);
    });
    return loading;
  }
</script>

<script lang="ts">
  let {
    siteKey,
    onToken,
    onError,
  }: {
    siteKey: string;
    /** called with a token, or '' when the token expires */
    onToken: (token: string) => void;
    onError?: () => void;
  } = $props();

  let el: HTMLDivElement;
  let widgetId: string | null = null;
  let api: TurnstileApi | null = null;

  export function reset() {
    onToken('');
    if (api && widgetId) api.reset(widgetId);
  }

  $effect(() => {
    let cancelled = false;
    loadTurnstile()
      .then((t) => {
        if (cancelled) return;
        api = t;
        widgetId = t.render(el, {
          sitekey: siteKey,
          action: 'report',
          callback: (token: string) => onToken(token),
          'expired-callback': () => onToken(''),
          'error-callback': () => {
            onToken('');
            onError?.();
          },
        });
      })
      .catch(() => onError?.());
    return () => {
      cancelled = true;
      if (api && widgetId) api.remove(widgetId);
      widgetId = null;
    };
  });
</script>

<div class="turnstile" bind:this={el}></div>

<style>
  .turnstile {
    min-height: 65px;
    margin: 0.5rem 0;
  }
</style>
