
/* =========================================================
   K8 SYSTEMS POS — THEME AND UI BEHAVIOUR
   Light / dark theme, responsive tables and notifications
   ========================================================= */

(function () {
    "use strict";

    var KEY = "pos-theme";
    var root = document.documentElement;

    /* ---------- Theme storage ---------- */

    function readTheme() {
        try {
            return localStorage.getItem(KEY);
        } catch (error) {
            return null;
        }
    }

    function writeTheme(value) {
        try {
            localStorage.setItem(KEY, value);
        } catch (error) {
            /* Continue working when browser storage is unavailable. */
        }
    }

    function applyTheme(value) {
        var theme = value === "dark" ? "dark" : "light";

        root.setAttribute("data-theme", theme);

        return theme;
    }

    /* Apply the saved theme before the page is displayed. */
    var savedTheme = readTheme();

    applyTheme(
        savedTheme === "dark" || savedTheme === "light"
            ? savedTheme
            : "light"
    );

    /* ---------- Theme toggle ---------- */

    function initialiseThemeToggle() {
        var buttons = document.querySelectorAll("[data-theme-toggle]");

        function updateButtons() {
            var currentTheme = root.getAttribute("data-theme");
            var isLight = currentTheme === "light";

            buttons.forEach(function (button) {
                var label = isLight
                    ? "Switch to dark mode"
                    : "Switch to light mode";

                button.setAttribute("aria-label", label);
                button.setAttribute("title", label);
                button.setAttribute("aria-pressed", isLight ? "true" : "false");
            });
        }

        buttons.forEach(function (button) {
            if (button.dataset.themeInitialised === "true") {
                return;
            }

            button.dataset.themeInitialised = "true";

            button.addEventListener("click", function () {
                var current = root.getAttribute("data-theme");
                var next = current === "light" ? "dark" : "light";

                applyTheme(next);
                writeTheme(next);
                updateButtons();
            });
        });

        updateButtons();
    }

    /* ---------- Mobile responsive tables ---------- */

    function initialiseResponsiveTables() {
        if (!document.body.classList.contains("has-shell")) {
            return;
        }

        var tables = document.querySelectorAll("main table");

        tables.forEach(function (table) {
            /*
             * Do not automatically convert tables that explicitly
             * opt out using data-no-stack.
             */
            if (table.hasAttribute("data-no-stack")) {
                return;
            }

            if (table.dataset.responsiveInitialised === "true") {
                return;
            }

            var rows = Array.prototype.slice.call(
                table.querySelectorAll("tr")
            );

            var headerRow = rows.find(function (row) {
                return row.querySelector("th") &&
                    !row.querySelector("td");
            });

            if (!headerRow) {
                return;
            }

            var headers = Array.prototype.map.call(
                headerRow.children,
                function (cell) {
                    return cell.textContent.trim();
                }
            );

            table.classList.add("stack");
            headerRow.classList.add("hdr");

            rows.forEach(function (row) {
                if (row === headerRow) {
                    return;
                }

                Array.prototype.forEach.call(
                    row.children,
                    function (cell, index) {
                        if (
                            headers[index] &&
                            !cell.hasAttribute("colspan") &&
                            !cell.hasAttribute("data-label")
                        ) {
                            cell.setAttribute(
                                "data-label",
                                headers[index]
                            );
                        }
                    }
                );
            });

            table.dataset.responsiveInitialised = "true";
        });
    }

    /* ---------- Toast notifications ---------- */

    function initialiseToasts() {
        document.querySelectorAll(".toast").forEach(function (toast) {
            if (toast.dataset.toastInitialised === "true") {
                return;
            }

            toast.dataset.toastInitialised = "true";

            var dismissed = false;
            var timeout = null;

            function closeToast() {
                if (dismissed) {
                    return;
                }

                dismissed = true;

                if (timeout) {
                    clearTimeout(timeout);
                }

                toast.classList.add("out");

                window.setTimeout(function () {
                    if (toast.parentNode) {
                        toast.remove();
                    }
                }, 320);
            }

            toast.addEventListener("click", closeToast);

            timeout = window.setTimeout(
                closeToast,
                toast.classList.contains("error") ? 8000 : 4500
            );
        });
    }

    /* ---------- Initialise page ---------- */

    function initialise() {
        initialiseThemeToggle();
        initialiseResponsiveTables();
        initialiseToasts();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initialise);
    } else {
        initialise();
    }

})();
