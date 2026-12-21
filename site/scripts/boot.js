try {
  var savedTheme = localStorage.getItem('linkget.theme');
  if (savedTheme === 'light' || savedTheme === 'dark') {
    var meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.content = savedTheme;
  }
  var params = new URLSearchParams(location.search);
  var queryLang = params.get('lang');
  var savedLang = localStorage.getItem('linkget.lang');
  if (queryLang === 'zh' || queryLang === 'zh-Hans') {
    document.documentElement.lang = 'zh-Hans';
  } else if (queryLang === 'en') {
    document.documentElement.lang = 'en';
  } else if (savedLang === 'zh-Hans') {
    document.documentElement.lang = 'zh-Hans';
  }
} catch (e) {}
