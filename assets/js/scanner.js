/* Counter scanner: reads a clearance-slip QR code with the device camera and fills the Verify Slip form.
   Uses the built-in BarcodeDetector when the browser has it, otherwise the bundled jsQR decoder.
   Cameras need HTTPS (or localhost). */
(function () {
    "use strict";
    const form = document.getElementById("verify-form");
    const tokenInput = document.getElementById("slip-token-input");
    const codeInput = document.getElementById("slip-code-input");
    const openButton = document.getElementById("scan-open");
    if (!form || !tokenInput || !openButton) return;

    const dialog = document.createElement("dialog");
    dialog.id = "scan-dialog";
    dialog.setAttribute("aria-labelledby", "scan-title");
    dialog.innerHTML = '<div class="scan-box"><h2 id="scan-title">Scan clearance slip</h2>'
        + '<div class="scan-frame"><video id="scan-video" playsinline muted></video><i class="scan-aim" aria-hidden="true"></i></div>'
        + '<p id="scan-status" class="scan-status" role="status" aria-live="polite">Starting camera&hellip;</p>'
        + '<div class="scan-actions"><button class="btn btn-outline" id="scan-close" type="button">Cancel</button></div></div>';
    document.body.appendChild(dialog);
    const video = dialog.querySelector("#scan-video");
    const status = dialog.querySelector("#scan-status");

    const canvas = document.createElement("canvas");
    const context = canvas.getContext("2d", { willReadFrequently: true });
    let stream = null;
    let running = false;
    let detector = null;
    let frameErrorReported = false;

    function decodeCanvas() {
        const image = context.getImageData(0, 0, canvas.width, canvas.height);
        const result = window.jsQR ? window.jsQR(image.data, image.width, image.height, { inversionAttempts: "dontInvert" }) : null;
        return result ? result.data : "";
    }

    function stop() {
        running = false;
        if (stream) stream.getTracks().forEach(function (track) { track.stop(); });
        stream = null;
        video.srcObject = null;
    }

    function finish(text) {
        stop();
        dialog.close();
        const value = String(text).trim();
        if (/^ECH-[A-Z0-9]+$/i.test(value) && codeInput) {
            codeInput.value = value.toUpperCase();
            tokenInput.value = "";
        } else {
            tokenInput.value = value.slice(0, 512);
            if (codeInput) codeInput.value = "";
        }
        if (form.requestSubmit) form.requestSubmit(); else form.dispatchEvent(new Event("submit", { cancelable: true }));
    }

    async function frame() {
        if (!running) return;
        try {
            if (video.readyState >= 2 && video.videoWidth) {
                let found = "";
                if (detector) {
                    try {
                        const codes = await detector.detect(video);
                        if (codes.length) found = codes[0].rawValue;
                    } catch (error) {
                        detector = null;
                        status.textContent = "Using the built-in QR reader...";
                    }
                }
                if (!found && window.jsQR) {
                    canvas.width = video.videoWidth;
                    canvas.height = video.videoHeight;
                    context.drawImage(video, 0, 0);
                    found = decodeCanvas();
                }
                if (found) {
                    finish(found);
                    return;
                }
                frameErrorReported = false;
                status.textContent = "Point the camera at the student's QR code.";
            }
        } catch (error) {
            if (!frameErrorReported) {
                frameErrorReported = true;
                status.textContent = "Unable to read the camera image. Keep the QR centered and try again.";
                console.error("QR camera frame could not be decoded:", error);
            }
        }
        setTimeout(function () { requestAnimationFrame(frame); }, 120);
    }

    async function start() {
        status.textContent = "Starting camera…";
        if (window.isSecureContext === false) {
            status.textContent = "Camera access requires HTTPS or localhost. Open the secure Hub URL or paste the signed token.";
            return;
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            status.textContent = "This browser cannot open the camera here. Use HTTPS or localhost, or paste the code instead.";
            return;
        }
        try {
            if ("BarcodeDetector" in window) {
                try { detector = new BarcodeDetector({ formats: ["qr_code"] }); } catch (error) { detector = null; }
            }
            stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
            video.srcObject = stream;
            await video.play();
            status.textContent = "Point the camera at the student's QR code.";
            running = true;
            frame();
        } catch (error) {
            if (error && error.name === "NotAllowedError") {
                status.textContent = "Camera permission was denied. Allow camera access in your browser settings, then try again.";
            } else if (error && error.name === "NotFoundError") {
                status.textContent = "No camera was found. Connect a camera or paste the signed token instead.";
            } else if (error && error.name === "NotReadableError") {
                status.textContent = "The camera is busy in another app. Close that app and try again.";
            } else {
                status.textContent = "The camera could not be started. Check browser permissions or paste the signed token.";
                console.error("QR camera could not be started:", error);
            }
        }
    }

    openButton.addEventListener("click", function () { dialog.showModal(); start(); });
    dialog.querySelector("#scan-close").addEventListener("click", function () { stop(); dialog.close(); });
    dialog.addEventListener("close", stop);
    window.HubScanner = { decodeCanvas: decodeCanvas, canvas: canvas, context: context };
})();
