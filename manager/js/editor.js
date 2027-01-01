// Compact the legacy editor options until the new form is mounted.
(() => {
  const editor = document.getElementById("memory-editor");
  if (editor) {
    // Compact the server-rendered choices without changing any allowed values.
    for (const group of editor.querySelectorAll(".editor-options .choice-fieldset")) {
      const radios = Array.from(group.querySelectorAll('input[type="radio"]'));
      if (!radios.length || !radios.some(radio => radio.checked)) continue;
      const label = document.createElement("label");
      label.className = "field";
      label.textContent = group.querySelector("legend").textContent;
      const select = document.createElement("select");
      select.name = radios[0].name;
      select.required = true;
      if (select.name === "memory_scope") select.setAttribute("aria-describedby", "memory_scope-hint");
      for (const radio of radios) {
        const text = radio.labels[0].textContent.trim().replace(/^L[0-4]\s+/, "");
        select.add(new Option(text, radio.value, radio.defaultChecked, radio.checked));
      }
      label.append(select);
      group.replaceWith(label);
    }
    const scope = editor.elements.namedItem("scope");
    const updateDestination = () => {
      editor.querySelector("[data-editor-destination]").textContent =
        scope?.value === "user" ? "· 个人手记" : "· 知识库";
    };
    editor.addEventListener("change", updateDestination);
    updateDestination();
    window.addEventListener("pageshow", event => {
      updateDestination();
      if (!event.persisted && document.activeElement?.id === "detail-title") {
        editor.querySelector("[autofocus]")?.focus({ preventScroll: true });
      }
    });
  }
})();
