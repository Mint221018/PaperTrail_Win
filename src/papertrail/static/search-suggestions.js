import {h} from './ui.js';

/** Native suggestions support touch and keyboard. Cancel older requests as the user types. */
export function attachSuggestions(input, kind, listId, selectedBackend=()=>'') {
  const options = h('datalist', {id:listId});
  input.setAttribute('list', listId);
  input.setAttribute('autocomplete', 'off');
  let timer, pending;
  const clear = () => {
    clearTimeout(timer);
    pending?.abort();
    options.replaceChildren();
  };
  const update = event => {
    clear();
    const text = input.value.trim();
    if (event.isComposing || text.length < 2 || /^(10\.|doi:|https?:)/i.test(text)) return;
    timer = setTimeout(async () => {
      const controller = new AbortController();
      pending = controller;
      try {
        const params = new URLSearchParams({q:text,kind,backend:selectedBackend()});
        const response = await fetch('/api/search-suggestions?'+params, {signal:controller.signal});
        if (!response.ok) return;
        const data = await response.json();
        if (!controller.signal.aborted && input.isConnected && input.value.trim()===text) {
          options.replaceChildren(...data.items.slice(0,6).map(value => h('option',{value})));
        }
      } catch {
        // Suggestions are optional; the normal submit remains available.
      }
    }, 220);
  };
  input.addEventListener('input', update);
  input.addEventListener('compositionend', update);
  return options;
}
