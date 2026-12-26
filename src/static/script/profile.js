const profileForm = document.getElementById("profile-form");
if (profileForm) {
    const preview = profileForm.querySelector(".profile-preview");
    const displayName = profileForm.elements.display_name;
    function updateProfilePreview() {
        const color = profileForm.querySelector('[name="profile_color"]:checked + span i').style.backgroundColor;
        const icon = profileForm.querySelector('[name="profile_icon"]:checked + span path');
        preview.querySelector("strong").textContent = displayName.value.trim() || displayName.placeholder;
        preview.querySelector("svg").setAttribute("stroke", color);
        preview.querySelector("path").setAttribute("d", icon.getAttribute("d"));
        profileForm.querySelector(".profile-icons").style.color = color;
    }
    profileForm.addEventListener("input", updateProfilePreview);
    updateProfilePreview();
}
