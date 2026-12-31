(() => {
    const dialog = document.getElementById("mailConfirmDialog");
    if (!dialog) return;
    const edition = document.getElementById("mailEdition");
    const campaign = document.getElementById("mailActions").dataset.campaign;
    const updatePreview = () => {
        document.getElementById("mailPreview").href = "/last_mail_newsletter?edition=" + encodeURIComponent(edition.value);
    };
    edition.addEventListener("change", updatePreview);
    updatePreview();
    let target = "false";
    let sending = false;
    const buttons = [...document.querySelectorAll("[data-send-mail]")];
    const enabledButtons = buttons.filter(button => !button.disabled);
    buttons.forEach(button => button.addEventListener("click", () => {
        if (sending) return;
        target = button.dataset.sendMail;
        document.getElementById("mailConfirmText").textContent = target === "true"
            ? "Novoletne novičke bodo poslane vsem prejemnikom na seznamu glede na njihov dostop. Si preveril predogled, seznam prejemnikov in testno sporočilo?"
            : `Različico »${edition.selectedOptions[0].textContent}« pošljem samo na tvoje shranjene e-naslove?`;
        dialog.showModal();
    }));
    document.getElementById("cancelMail").addEventListener("click", () => dialog.close());
    document.getElementById("confirmMail").addEventListener("click", async () => {
        if (sending) return;
        dialog.close(); sending = true; enabledButtons.forEach(button => { button.disabled = true; });
        document.getElementById("mailActions").setAttribute("aria-busy", "true");
        const status = document.getElementById("results"); status.hidden = false; status.dataset.kind = "success"; status.textContent = "Dodajam sporočila v vrsto za pošiljanje. Počakaj na potrditev.";
        status.scrollIntoView({block: "nearest"});
        document.getElementById("mailRecipientsResult").hidden = true;
        try {
            const response = await fetch("/admin/send_emails", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content }, body: JSON.stringify({ campaign, whole_list: target, ...(target === "false" ? { edition: edition.value } : {}) }) });
            const data = await response.json();
            if (!response.ok || data.error || !Array.isArray(data.emails) || !Number.isFinite(Number(data.queued))) throw new Error(data.error || "unavailable");
            status.textContent = target === "false" ? "Testno sporočilo je v vrsti za pošiljanje samo tebi." : `Število prejemnikov v vrsti za pošiljanje: ${data.queued}.`;
            document.getElementById("emails").textContent = data.emails.join("\n");
            document.getElementById("mailRecipientsResult").hidden = false;
        } catch (_error) {
            status.dataset.kind = "error";
            status.textContent = "Pošiljanja ni bilo mogoče potrditi. Pred ponovitvijo preveri poštni predal ali sistemski dnevnik, da ne pošlješ podvojenih sporočil.";
        } finally {
            sending = false;
            enabledButtons.forEach(button => { button.disabled = false; });
            document.getElementById("mailActions").removeAttribute("aria-busy");
        }
    });
})();
