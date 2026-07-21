(function () {
  "use strict";

  // Marca el documento como "con JS activo" apenas corre el script.
  // El CSS solo oculta [data-reveal] cuando existe la clase "js" en <html>,
  // así que si este script no llega a correr, el contenido queda visible
  // de entrada (progressive enhancement).
  document.documentElement.classList.add("js");

  var revealItems = document.querySelectorAll("[data-reveal]");
  if (!revealItems.length) {
    return;
  }

  if (!("IntersectionObserver" in window)) {
    revealItems.forEach(function (item) {
      item.classList.add("is-visible");
    });
    return;
  }

  var observer = new IntersectionObserver(
    function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          observer.unobserve(entry.target);
        }
      });
    },
    {
      threshold: 0.15,
      rootMargin: "0px 0px -40px 0px",
    }
  );

  revealItems.forEach(function (item) {
    observer.observe(item);
  });
})();
