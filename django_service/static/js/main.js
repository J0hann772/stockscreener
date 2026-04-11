document.addEventListener("DOMContentLoaded", function () {

    console.log("main.js подключен");

    // Переключение тёмной/светлой темы
    const themeToggle = document.getElementById('themeToggle');
    const themeIcon = document.getElementById('themeIcon');
    const root = document.documentElement;

    const savedTheme = localStorage.getItem('theme');
    if (savedTheme === 'dark') {
        root.setAttribute('data-bs-theme', 'dark');
        if (themeIcon) {
            themeIcon.classList.replace('bi-moon-stars', 'bi-sun');
        }
    } else {
        root.setAttribute('data-bs-theme', 'light');
        if (themeIcon) {
            themeIcon.classList.replace('bi-sun', 'bi-moon-stars');
        }
    }

    if (themeToggle) {
        themeToggle.addEventListener('click', function () {
            const currentTheme = root.getAttribute('data-bs-theme');
            if (currentTheme === 'light') {
                root.setAttribute('data-bs-theme', 'dark');
                localStorage.setItem('theme', 'dark');

                if (themeIcon) {
                    themeIcon.classList.replace('bi-moon-stars', 'bi-sun');
                }

            } else {
                root.setAttribute('data-bs-theme', 'light');
                localStorage.setItem('theme', 'light');

                if (themeIcon) {
                    themeIcon.classList.replace('bi-sun', 'bi-moon-stars');
                }
            }
        });
    }

});


// Функция для получения CSRF-токена (для AJAX)
function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(
                    cookie.substring(name.length + 1)
                );
                break;
            }
        }
    }
    return cookieValue;
}