document.addEventListener('click', async (event) => {
  const add = event.target.closest('[data-add-row]');
  if (add) {
    const group = add.closest('[data-repeat]');
    group.querySelector('[data-rows]').append(group.querySelector('template').content.cloneNode(true));
  }
  const remove = event.target.closest('[data-remove-row]');
  if (remove) {
    remove.closest('.repeat-row').remove();
  }
  const copy = event.target.closest('[data-copy]');
  if (copy) {
    const input = copy.parentElement.querySelector('[data-copy-target]');
    input.select();
    try {
      await navigator.clipboard.writeText(input.value);
      copy.textContent = 'Copied';
    } catch {
      copy.textContent = 'Select and copy the link';
    }
  }
});

const weather = document.querySelector('form[data-weather-url]');
if (weather) {
  const value = weather.querySelector('input[name="weather"]');
  fetch(weather.dataset.weatherUrl)
    .then((response) => response.ok ? response.json() : null)
    .then((result) => {
      if (result?.observation && value && !value.value) {
        value.value = result.observation.summary;
      }
    })
    .catch(() => {});
}
