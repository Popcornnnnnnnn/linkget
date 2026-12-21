(function () {
  var savedTheme = null;
  var savedLang = null;
  try {
    savedTheme = localStorage.getItem('linkget.theme');
    savedLang = localStorage.getItem('linkget.lang');
  } catch (e) {}

  if (savedTheme === 'light' || savedTheme === 'dark') {
    var meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = savedTheme;
  }

  var queryLang = null;
  try {
    queryLang = new URLSearchParams(location.search).get('lang');
  } catch (e) {}

  if (queryLang === 'zh' || queryLang === 'zh-Hans') {
    document.documentElement.lang = 'zh-Hans';
  } else if (queryLang === 'en') {
    document.documentElement.lang = 'en';
  } else if (savedLang === 'zh-Hans') {
    document.documentElement.lang = 'zh-Hans';
  }
})();
