// Fade in elements on load
document.addEventListener("DOMContentLoaded", () => {
    const fadeElements = document.querySelectorAll(".glass-card, h1, h2");
    fadeElements.forEach((el, index) => {
        el.classList.add("fade-in");
        el.style.animationDelay = `${index * 0.1}s`;
    });
});

function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
}

// Mood Selector API Call
function addMood(value) {
    fetch('/api/mood', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken()
        },
        body: JSON.stringify({ value: value })
    })
    .then(async response => {
        if (response.status === 401) {
            window.location.href = '/login';
            return null;
        }
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(data.error || 'Unable to save mood right now.');
        }
        return data;
    })
    .then(data => {
        if (data && data.success) {
            window.location.reload();
        }
    })
    .catch(err => {
        console.error('Mood save failed:', err);
    });
}
