document.addEventListener("DOMContentLoaded", () => {
  const quickForm = document.querySelector("[data-quick-register]");
  if (quickForm) {
    const designationSource = quickForm.querySelector("[data-designation-source]");
    const designationTarget = quickForm.querySelector("input[name='designation_materiel']");
    const syncDesignation = () => {
      if (designationSource && designationTarget) {
        designationTarget.value = designationSource.value;
      }
    };
    if (designationSource && designationTarget) {
      designationSource.addEventListener("input", syncDesignation);
      designationSource.addEventListener("change", syncDesignation);
      quickForm.addEventListener("submit", syncDesignation);
      syncDesignation();
    }

    const updateQuickForm = () => {
      const nature = quickForm.querySelector("input[name='nature']:checked")?.value;
      const action = quickForm.querySelector("input[name='action']:checked")?.value || "STOCKER";
      quickForm.querySelectorAll("[data-section='fongible']").forEach((node) => {
        node.hidden = nature !== "FONGIBLE";
      });
      quickForm.querySelectorAll("[data-section='non-fongible']").forEach((node) => {
        node.hidden = nature !== "NON_FONGIBLE";
      });
      quickForm.querySelectorAll("[data-section='affectation']").forEach((node) => {
        node.hidden = action !== "AFFECTER";
      });
      // Suggestions de categorie : liste selon la nature selectionnee.
      const categorieInput = quickForm.querySelector("input[name='categorie']");
      if (categorieInput) {
        categorieInput.setAttribute(
          "list",
          nature === "NON_FONGIBLE"
            ? "dl-categorie-non-fongible"
            : "dl-categorie-fongible"
        );
      }
    };
    quickForm.addEventListener("change", (event) => {
      if (event.target.name === "nature" || event.target.name === "action") {
        updateQuickForm();
      }
    });
    updateQuickForm();
  }
});
