// The editor and the public link use the same colors and contrast rules.
const BookingAppearance = (() => {
  const palettes = {
    fluxo: ['Fluxo', '#1539db', '#b9fbe5'],
    jade: ['Jade', '#006355', '#93f5c7'],
    noite: ['Grafite', '#202531', '#e0e5ec'],
    ambar: ['Ouro', '#362819', '#f9cd79'],
    iris: ['Íris', '#5833be', '#dfc9ff'],
    rosa: ['Cereja', '#8e1d48', '#ffc4d5'],
    terra: ['Terracota', '#a3391e', '#ffdbb5'],
    lima: ['Lima', '#181b21', '#e5f437']
  };
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const custom = color => /^#[0-9a-f]{6}$/i.test(color);
  function luminance(hex) {
    const channels = hex.slice(1).match(/../g).map(value => {
      const c = parseInt(value, 16) / 255;
      return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
    });
    return channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722;
  }
  function ink(hex) {
    return luminance(hex) > .179 ? '#000000' : '#ffffff';
  }
  function apply(element, theme, mode) {
    const dark = mode === 'auto' ? system.matches : mode === 'dark';
    const [, brand, accent] = custom(theme)
      ? ['Personalizado', theme, ink(theme) === '#ffffff' ? '#e0f7f1' : '#151a23']
      : (Object.hasOwn(palettes, theme) ? palettes[theme] : palettes.fluxo);
    // Keep the chosen hue on the cover even if it is too pale for small text.
    const lightAction = luminance(brand) < .153 ? brand : '#171d29';
    const darkAction = [accent, brand].find(color => luminance(color) > .42) || '#f4f6ff';
    const action = dark ? darkAction : lightAction;
    element.dataset.appearance = dark ? 'dark' : 'light';
    const values = {
      brand, accent, 'brand-ink': ink(brand), 'accent-ink': ink(accent),
      action, 'action-ink': ink(action), brass: action
    };
    for (const [key, value] of Object.entries(values)) element.style.setProperty('--' + key, value);
    return {dark, brand};
  }
  return {palettes, custom, apply, system};
})();
