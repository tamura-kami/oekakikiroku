(function () {
  const lightboxEl = document.getElementById("lightbox");
  const lightboxImgEl = document.getElementById("lightbox-img");
  const lightboxAltEl = document.getElementById("lightbox-alt");
  const lightboxCloseEl = document.getElementById("lightbox-close");
  if (!lightboxEl) return;

  function openLightbox(src, alt) {
    lightboxImgEl.src = src;
    lightboxImgEl.alt = alt || "";
    lightboxAltEl.textContent = alt || "";
    lightboxEl.classList.remove("hidden");
  }

  function closeLightbox() {
    lightboxEl.classList.add("hidden");
    lightboxImgEl.src = "";
  }

  document.addEventListener("click", (e) => {
    const img = e.target.closest('img[data-lightbox="true"]');
    if (img) {
      openLightbox(img.src, img.alt);
    }
  });

  lightboxCloseEl.addEventListener("click", closeLightbox);
  lightboxEl.addEventListener("click", (e) => {
    if (e.target === lightboxEl) closeLightbox();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !lightboxEl.classList.contains("hidden")) {
      closeLightbox();
    }
  });
})();
