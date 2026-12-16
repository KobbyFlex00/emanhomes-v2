/*
 * Admin photo uploads on Vercel.
 *
 * Vercel refuses any request over 4.5 MB before it reaches Django, so a save
 * carrying a few phone photos fails with a bare error page. This script:
 *   1. shrinks each picked photo in the browser (longest side 2000 px, JPEG),
 *      so a typical 5-8 MB phone photo becomes well under 1 MB;
 *   2. stops a save whose photos still add up to more than the limit, and says
 *      what to do instead.
 * Without JavaScript the admin works as before; only the size help is lost.
 */
(function () {
    'use strict';

    var MAX_SIDE = 2000;              // pixels, longest side
    var QUALITY = 0.85;               // JPEG quality
    var SHRINK_ABOVE = 1024 * 1024;   // leave photos under 1 MB alone (unless huge in pixels)
    var SAVE_LIMIT = 4 * 1024 * 1024; // keep clear of Vercel's 4.5 MB request limit
    var SHRINKABLE = /^image\/(jpeg|png|webp)$/;

    var pending = 0;

    function mb(bytes) {
        return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    }

    function noteFor(input) {
        var note = input.parentNode.querySelector('.eman-upload-note');
        if (!note) {
            note = document.createElement('div');
            note.className = 'eman-upload-note help';
            input.parentNode.appendChild(note);
        }
        return note;
    }

    function loadBitmap(file) {
        if (window.createImageBitmap) {
            // 'from-image' keeps phone photos the right way up (EXIF orientation).
            return createImageBitmap(file, { imageOrientation: 'from-image' }).catch(function () {
                return createImageBitmap(file);
            });
        }
        return new Promise(function (resolve, reject) {
            var url = URL.createObjectURL(file);
            var img = new Image();
            img.onload = function () { URL.revokeObjectURL(url); resolve(img); };
            img.onerror = function () { URL.revokeObjectURL(url); reject(new Error('unreadable image')); };
            img.src = url;
        });
    }

    function shrink(file) {
        if (!SHRINKABLE.test(file.type)) return Promise.resolve(file);
        return loadBitmap(file).then(function (bitmap) {
            var width = bitmap.width;
            var height = bitmap.height;
            var scale = Math.min(1, MAX_SIDE / Math.max(width, height));
            if (scale === 1 && file.size <= SHRINK_ABOVE) return file;

            var canvas = document.createElement('canvas');
            canvas.width = Math.round(width * scale);
            canvas.height = Math.round(height * scale);
            var ctx = canvas.getContext('2d');
            ctx.fillStyle = '#ffffff'; // JPEG has no transparency: put PNG cut-outs on white
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
            if (bitmap.close) bitmap.close();

            return new Promise(function (resolve) {
                canvas.toBlob(function (blob) {
                    if (!blob || blob.size >= file.size) { resolve(file); return; }
                    var name = file.name.replace(/\.[^.]+$/, '') + '.jpg';
                    resolve(new File([blob], name, { type: 'image/jpeg', lastModified: Date.now() }));
                }, 'image/jpeg', QUALITY);
            });
        }).catch(function () {
            return file; // the browser could not read it: upload the original unchanged
        });
    }

    function handlePick(input) {
        var file = input.files && input.files[0];
        if (!file || !window.DataTransfer) return;
        var note = noteFor(input);
        note.textContent = 'Preparing photo…';
        pending += 1;
        shrink(file).then(function (result) {
            if (result !== file) {
                var transfer = new DataTransfer();
                transfer.items.add(result);
                input.files = transfer.files;
                note.textContent = 'Photo resized for upload: ' + mb(file.size) + ' → ' + mb(result.size) + '.';
            } else {
                note.textContent = 'Photo size: ' + mb(file.size) + '.';
            }
        }).finally(function () {
            pending -= 1;
        });
    }

    function pickedBytes(form) {
        var total = 0;
        form.querySelectorAll('input[type="file"]').forEach(function (input) {
            Array.prototype.forEach.call(input.files || [], function (f) { total += f.size; });
        });
        return total;
    }

    function showFormError(form, text) {
        var box = form.querySelector('.eman-upload-error');
        if (!box) {
            box = document.createElement('p');
            box.className = 'errornote eman-upload-error';
            box.setAttribute('role', 'alert');
            form.insertBefore(box, form.firstChild);
        }
        box.textContent = text;
        box.scrollIntoView({ block: 'center' });
    }

    document.addEventListener('change', function (event) {
        var input = event.target;
        if (input.matches && input.matches('input[type="file"]')) handlePick(input);
    });

    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form.querySelector('input[type="file"]')) return;
        if (pending > 0) {
            event.preventDefault();
            showFormError(form, 'Photos are still being prepared. Wait a moment, then save again.');
            return;
        }
        var total = pickedBytes(form);
        if (total > SAVE_LIMIT) {
            event.preventDefault();
            showFormError(
                form,
                'The photos chosen add up to ' + mb(total) + ', but one save can carry at most ' +
                mb(SAVE_LIMIT) + '. Remove some photos, save, then add the rest in another save.'
            );
        }
    }, true);
})();
