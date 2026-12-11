// /admin_ui/assets/admin-shell.mjs
const header=document.querySelector('.mm-admin-header'),footer=document.querySelector('.mm-admin-footer');
function size(){if(header)document.documentElement.style.setProperty('--mm-header',`${header.offsetHeight}px`);if(footer)document.documentElement.style.setProperty('--mm-footer',`${footer.offsetHeight}px`);}
size();if(typeof ResizeObserver!=='undefined'){const observer=new ResizeObserver(size);if(header)observer.observe(header);if(footer)observer.observe(footer);}window.addEventListener('resize',size);
function active(){const hash=location.hash||'#admin-data';document.querySelectorAll('.mm-admin-tabs a').forEach(a=>{if(new URL(a.href).pathname===location.pathname&&new URL(a.href).hash===hash)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});}
active();window.addEventListener('hashchange',active);
