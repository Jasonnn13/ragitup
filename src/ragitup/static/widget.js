// Adds a chat button to a website. The server fills in the settings of each assistant.
(() => {
  const config = WIDGET_CONFIG;
  const { user } = document.currentScript.dataset;
  const host = document.createElement("div");
  // Keeps the styles of the website and the button apart.
  const root = host.attachShadow({ mode: "open" });
  const styles = new CSSStyleSheet();
  styles.replaceSync(`
    button, iframe { position: fixed; ${config.position}: 20px; z-index: 2147483000; }
    button {
      bottom: 20px; max-width: min(18rem, calc(100vw - 40px)); padding: 12px 20px;
      overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
      border: 0; border-radius: 24px; box-shadow: 0 2px 10px rgb(0 0 0 / .25);
      background: ${config.color}; color: ${config.textColor};
      font: 600 16px/1.4 system-ui, sans-serif; cursor: pointer;
    }
    button:focus-visible { outline: 3px solid ${config.color}; outline-offset: 3px; }
    iframe {
      bottom: 80px; width: 400px; height: min(620px, calc(100vh - 100px));
      border: 1px solid rgb(128 128 128 / .4); border-radius: 12px; background: Canvas;
      box-shadow: 0 6px 30px rgb(0 0 0 / .25);
    }
    [hidden] { display: none; }
    @media (max-width: 480px) {
      iframe { inset: 0; width: 100%; height: 100%; border: 0; border-radius: 0; }
    }
  `);
  root.adoptedStyleSheets = [styles];

  const button = document.createElement("button");
  button.type = "button";
  button.hidden = true;
  const frame = document.createElement("iframe");
  frame.src = config.url + (user ? `#${new URLSearchParams({ user })}` : "");
  frame.title = config.name;
  frame.hidden = true;

  const show = (open) => {
    frame.hidden = !open;
    button.textContent = open ? "Close" : `Ask ${config.name}`;
    button.setAttribute("aria-expanded", open);
    (open ? frame : button).focus();
  };
  button.addEventListener("click", () => show(frame.hidden));
  window.addEventListener("message", (event) => {
    if (event.source !== frame.contentWindow) return;
    // Until the chat reports, it may be blocked on this website, so there is nothing to open.
    if (event.data?.ragitup === "ready" && button.hidden) {
      button.hidden = false;
      button.textContent = `Ask ${config.name}`;
      button.setAttribute("aria-expanded", "false");
    }
    if (event.data?.ragitup === "close") show(false);
  });
  root.append(button, frame);
  document.body.append(host);
})();
