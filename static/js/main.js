// -----------------------------------------------------------------------
// Dark mode
// -----------------------------------------------------------------------
function toggleDark() {
    fetch('/api/toggle-dark', { method: 'POST' })
        .then(r => r.json())
        .then(data => {
            document.documentElement.setAttribute(
                'data-theme', data.dark_mode ? 'dark' : 'light'
            );
            const cb = document.getElementById('darkModeToggle');
            if (cb) cb.checked = data.dark_mode;
        })
        .catch(() => {});
}

// -----------------------------------------------------------------------
// Mobile nav menu
// -----------------------------------------------------------------------
function toggleMobileMenu() {
    const links = document.getElementById('navLinks');
    if (!links) return;
    links.classList.toggle('nav-open');
}

// -----------------------------------------------------------------------
// User dropdown
// -----------------------------------------------------------------------
function toggleUserMenu() {
    const dd = document.getElementById('userDropdown');
    if (!dd) return;
    dd.classList.toggle('dropdown-open');
}

document.addEventListener('click', function (e) {
    const wrap = document.getElementById('userDropdown');
    const btn  = document.getElementById('avatarBtn');
    if (wrap && !wrap.contains(e.target) && e.target !== btn) {
        wrap.classList.remove('dropdown-open');
    }
    const links = document.getElementById('navLinks');
    const menuBtn = document.getElementById('mobileMenuBtn');
    if (links && menuBtn && !links.contains(e.target) && !menuBtn.contains(e.target)) {
        links.classList.remove('nav-open');
    }
});

// -----------------------------------------------------------------------
// Toast auto-dismiss
// -----------------------------------------------------------------------
document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('[data-auto-dismiss]').forEach(function (toast) {
        setTimeout(function () {
            toast.style.opacity = '0';
            toast.style.transform = 'translateX(110%)';
            setTimeout(() => toast.remove(), 400);
        }, 4000);
    });
});

// -----------------------------------------------------------------------
// Password visibility toggle
// -----------------------------------------------------------------------
function togglePassword(inputId) {
    const input = document.getElementById(inputId);
    if (!input) return;
    input.type = input.type === 'password' ? 'text' : 'password';
}

// -----------------------------------------------------------------------
// Password strength checker
// -----------------------------------------------------------------------
function checkPasswordStrength(value) {
    const fill  = document.getElementById('strengthFill');
    const label = document.getElementById('strengthLabel');
    if (!fill || !label) return;

    let score = 0;
    if (value.length >= 8)  score++;
    if (value.length >= 12) score++;
    if (/[A-Z]/.test(value)) score++;
    if (/[0-9]/.test(value)) score++;
    if (/[^A-Za-z0-9]/.test(value)) score++;

    const levels = [
        { pct: '20%',  color: '#e74c3c', text: 'Too weak'  },
        { pct: '40%',  color: '#e74c3c', text: 'Weak'      },
        { pct: '60%',  color: '#f39c12', text: 'Fair'      },
        { pct: '80%',  color: '#27ae60', text: 'Good'      },
        { pct: '100%', color: '#1d8348', text: 'Strong'    },
    ];
    const lvl = levels[Math.min(score, 4)];
    fill.style.width = lvl.pct;
    fill.style.background = lvl.color;
    label.textContent = lvl.text;
    label.style.color = lvl.color;
}
