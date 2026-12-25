(function () {
    'use strict';

    var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    function setupHero(hero) {
        var slides = Array.prototype.slice.call(hero.querySelectorAll('.edge-hero__slide'));
        var dots = Array.prototype.slice.call(hero.querySelectorAll('[data-hero-slide]'));
        var captions = Array.prototype.slice.call(hero.querySelectorAll('[data-hero-caption]'));
        var interval = Number(hero.dataset.interval) || 45000;
        if (slides.length < 2) return;
        hero.style.setProperty('--hero-interval', interval + 'ms');
        var current = 0;
        var timer = null;
        var startedAt = 0;
        var remaining = interval;
        var paused = false;

        function show(index) {
            current = (index + slides.length) % slides.length;
            slides.forEach(function (slide, i) { slide.classList.toggle('is-active', i === current); });
            dots.forEach(function (dot, i) {
                dot.classList.toggle('is-active', i === current);
                dot.setAttribute('aria-current', i === current ? 'true' : 'false');
            });
            captions.forEach(function (caption, i) {
                var active = i === current;
                caption.classList.toggle('is-active', active);
                // Only the visible caption can be reached by keyboard or screen reader.
                if (active) { caption.removeAttribute('tabindex'); caption.removeAttribute('aria-hidden'); }
                else { caption.setAttribute('tabindex', '-1'); caption.setAttribute('aria-hidden', 'true'); }
            });
        }
        function schedule(delay) {
            window.clearTimeout(timer);
            if (reducedMotion || paused) return;
            startedAt = Date.now();
            remaining = delay;
            timer = window.setTimeout(function () { show(current + 1); schedule(interval); }, delay);
        }
        function go(index) {
            // The new slide's dash starts filling from empty; restart the clock to match.
            show(index);
            schedule(interval);
        }
        function pause() {
            if (paused) return;
            paused = true;
            hero.classList.add('edge-hero--paused');
            window.clearTimeout(timer);
            remaining = Math.max(remaining - (Date.now() - startedAt), 0);
        }
        function resume() {
            if (!paused) return;
            paused = false;
            hero.classList.remove('edge-hero--paused');
            schedule(remaining);
        }
        dots.forEach(function (dot, i) { dot.addEventListener('click', function () { go(i); }); });
        hero.addEventListener('mouseenter', pause);
        hero.addEventListener('mouseleave', resume);
        document.addEventListener('visibilitychange', function () { if (document.hidden) pause(); else resume(); });
        hero.addEventListener('keydown', function (event) {
            if (event.key === 'ArrowRight') go(current + 1);
            if (event.key === 'ArrowLeft') go(current - 1);
        });
        show(0);
        schedule(interval);
    }

    function setupCarousels() {
        document.querySelectorAll('[data-carousel]').forEach(function (shell) {
            var track = shell.querySelector('.carousel-track');
            var previous = shell.querySelector('[data-carousel-prev]');
            var next = shell.querySelector('[data-carousel-next]');
            if (!track || !previous || !next) return;
            function distance() { return Math.max(track.clientWidth * .82, 280); }
            function atEnd() { return track.scrollLeft + track.clientWidth >= track.scrollWidth - 4; }
            function update() {
                previous.disabled = track.scrollLeft <= 4;
                next.disabled = atEnd();
            }
            previous.addEventListener('click', function () { track.scrollBy({ left: -distance(), behavior: 'smooth' }); });
            next.addEventListener('click', function () { track.scrollBy({ left: distance(), behavior: 'smooth' }); });
            track.addEventListener('scroll', update, { passive: true });
            window.addEventListener('resize', update);
            update();
            setupAutoplay(shell, track);
        });
    }

    // Listing carousels marked data-autoplay="ms" glide one card at a time and loop back
    // to the start. They stop while the visitor hovers, focuses, touches or scrolls
    // them away, and never move for visitors who ask for reduced motion.
    function setupAutoplay(shell, track) {
        var delay = Number(shell.dataset.autoplay);
        if (!delay || reducedMotion || track.children.length < 2) return;
        var holds = { hover: false, focus: false, touch: false, offscreen: false, hidden: false };
        var touchTimer;
        function held() { return Object.keys(holds).some(function (key) { return holds[key]; }); }
        function step() {
            if (held() || track.scrollWidth <= track.clientWidth + 4) return;
            if (track.scrollLeft + track.clientWidth >= track.scrollWidth - 4) {
                track.scrollTo({ left: 0, behavior: 'smooth' });
                return;
            }
            var card = track.children[0];
            var gap = parseFloat(window.getComputedStyle(track).columnGap) || 0;
            track.scrollBy({ left: card.getBoundingClientRect().width + gap, behavior: 'smooth' });
        }
        window.setInterval(step, delay);
        shell.addEventListener('mouseenter', function () { holds.hover = true; });
        shell.addEventListener('mouseleave', function () { holds.hover = false; });
        shell.addEventListener('focusin', function () { holds.focus = true; });
        shell.addEventListener('focusout', function () { holds.focus = false; });
        track.addEventListener('touchstart', function () {
            holds.touch = true;
            window.clearTimeout(touchTimer);
        }, { passive: true });
        track.addEventListener('touchend', function () {
            touchTimer = window.setTimeout(function () { holds.touch = false; }, delay * 2);
        }, { passive: true });
        document.addEventListener('visibilitychange', function () { holds.hidden = document.hidden; });
        if ('IntersectionObserver' in window) {
            new IntersectionObserver(function (entries) {
                holds.offscreen = !entries[0].isIntersecting;
            }, { threshold: .25 }).observe(shell);
        }
    }

    function setupReveals() {
        var elements = document.querySelectorAll('.reveal-on-scroll');
        if (!('IntersectionObserver' in window) || reducedMotion) {
            elements.forEach(function (element) { element.classList.add('is-visible'); });
            return;
        }
        var observer = new IntersectionObserver(function (entries, instance) {
            entries.forEach(function (entry) {
                if (entry.isIntersecting) { entry.target.classList.add('is-visible'); instance.unobserve(entry.target); }
            });
        }, { threshold: .12 });
        elements.forEach(function (element) { observer.observe(element); });
    }

    function setupCounters() {
        document.querySelectorAll('[data-counter]').forEach(function (element) {
            var target = Number(element.dataset.counter);
            if (!target || reducedMotion) { element.textContent = target || 0; return; }
            var start = 0;
            var duration = 900;
            var started = null;
            function tick(timestamp) {
                if (!started) started = timestamp;
                var progress = Math.min((timestamp - started) / duration, 1);
                element.textContent = Math.floor(progress * target);
                if (progress < 1) window.requestAnimationFrame(tick);
            }
            if ('IntersectionObserver' in window) {
                var observer = new IntersectionObserver(function (entries, instance) {
                    if (entries[0].isIntersecting) { window.requestAnimationFrame(tick); instance.disconnect(); }
                });
                observer.observe(element);
            } else { element.textContent = target; }
        });
    }

    function setupAutoSubmit() {
        // Selects marked data-autosubmit apply immediately; the Apply button remains for no-JS visitors.
        document.querySelectorAll('select[data-autosubmit]').forEach(function (select) {
            select.addEventListener('change', function () { select.form.submit(); });
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        setupAutoSubmit();
        document.querySelectorAll('[data-hero-carousel]').forEach(setupHero);
        setupCarousels();
        setupReveals();
        setupCounters();
    });
}());
