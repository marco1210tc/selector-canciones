"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("program");
const report = byId("report");
const songDialog = byId("song-dialog");
const reviewDialog = byId("review-dialog");
const exportButton = byId("export-button");
const sections = new Map();
const closingKey = "cierre";
const categoryLabels = { himnos: "Himno", canciones: "Canción" };
const inBrowser = location.pathname.startsWith("/demo/");
const apiReady = inBrowser || window.pywebview?.api
  ? Promise.resolve()
  : new Promise((resolve) => window.addEventListener("pywebviewready", resolve, { once: true }));
let activeSection = null;
let songSection = null;
let songRequest = 0;
let songs = [];

async function request(method, ...args) {
  await apiReady;
  if (!inBrowser) return window.pywebview.api[method](...args);

  const response = await fetch("/api/" + method, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(args),
  });
  if (!response.ok) throw new Error("No se pudo comunicar con el generador.");

  const disposition = response.headers.get("Content-Disposition");
  if (method === "generate" && disposition) {
    const filename = /filename="([^"]+)"/.exec(disposition)?.[1] || "culto.pptx";
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    return { ok: true, data: { filename } };
  }
  return response.json();
}

function showNotice(text, isError = false) {
  report.textContent = text;
  report.dataset.error = String(isError);
  report.hidden = !text;
}

function setError(control, messageBox, message = "") {
  messageBox.textContent = message;
  messageBox.hidden = !message;
  if (message) control.setAttribute("aria-invalid", "true");
  else control.removeAttribute("aria-invalid");
}

function updateProgress() {
  let ready = 0;
  for (const section of sections.values()) {
    const complete = Boolean(section.passage && section.song &&
      section.referenceError.hidden && section.songError.hidden);
    const error = !section.referenceError.hidden || !section.songError.hidden;
    section.step.dataset.complete = String(complete);
    section.step.dataset.error = String(error);
    section.step.setAttribute("aria-label", section.title + (complete ? ", lista" : error ? ", por revisar" : ""));
    section.number.textContent = complete ? "✓" : section.position;
    ready += Number(complete);
  }
  byId("progress").value = ready;
  byId("progress-label").textContent = ready + " de " + sections.size + " secciones listas";
}

function showSection(key, focus = true) {
  if (activeSection) {
    activeSection.panel.hidden = true;
    activeSection.step.removeAttribute("aria-current");
  }
  activeSection = key === closingKey
    ? { panel: byId("closing-panel"), step: byId("closing-step"), heading: byId("closing-heading") }
    : sections.get(key);
  activeSection.panel.hidden = false;
  activeSection.step.setAttribute("aria-current", "step");
  if (focus) {
    activeSection.step.scrollIntoView({ block: "nearest", inline: "nearest" });
    activeSection.heading.focus();
  }
}

function renderPassage(section) {
  const data = section.passage;
  section.passageBox.hidden = !data;
  if (data) {
    section.passageReference.textContent = data.reference;
    section.passageVersion.textContent = data.version;
    section.passageText.textContent = data.text;
    section.passageText.scrollTop = 0;
  }
}

function resetReference(section) {
  clearTimeout(section.lookupTimer);
  section.requestId += 1;
  section.passage = null;
  section.passageLoading.hidden = true;
  setError(section.input, section.referenceError);
  renderPassage(section);
}

async function lookupReference(section, explicit = false) {
  resetReference(section);
  const query = section.input.value.trim();
  if (!query) {
    if (explicit) setError(section.input, section.referenceError, "Escribe una cita bíblica.");
    updateProgress();
    return;
  }
  const id = section.requestId;
  section.passageLoading.hidden = false;
  updateProgress();
  try {
    const result = await request("find_passage", query);
    if (id !== section.requestId) return;
    if (result.ok) section.passage = result.data;
    else setError(section.input, section.referenceError, result.message);
  } catch (error) {
    if (id !== section.requestId) return;
    setError(section.input, section.referenceError, "No se pudo consultar la cita. Intenta de nuevo.");
  } finally {
    if (id === section.requestId) {
      section.passageLoading.hidden = true;
      renderPassage(section);
      updateProgress();
    }
  }
}

function selectSong(section, song) {
  section.song = song;
  section.songTitle.textContent = song ? song.title : "Sin canto seleccionado";
  section.songCategory.textContent = song ? categoryLabels[song.category] : "Himnos y canciones del banco local";
  section.songClear.hidden = !song;
  section.songChoose.textContent = song ? "Cambiar canto" : "Elegir canto";
  setError(section.songChoose, section.songError);
  updateProgress();
}

function makeSection(definition, index, definitions) {
  const panel = byId("section-template").content.firstElementChild.cloneNode(true);
  const get = (selector) => panel.querySelector(selector);
  const heading = get("h2");
  const input = get(".reference-input");
  const referenceError = get(".reference-error");
  const songError = get(".song-error");
  const songChoose = get(".song-choose");
  heading.id = definition.key + "-heading";
  heading.textContent = definition.title;
  panel.setAttribute("aria-labelledby", heading.id);
  input.id = definition.key + "-reference";
  get(".reference-label").htmlFor = input.id;
  referenceError.id = input.id + "-error";
  input.setAttribute("aria-describedby", referenceError.id);
  songError.id = definition.key + "-song-error";
  songChoose.setAttribute("aria-describedby", songError.id);

  const li = document.createElement("li");
  const step = document.createElement("button");
  const number = document.createElement("span");
  const label = document.createElement("span");
  step.type = "button";
  step.className = "step";
  number.className = "step-number";
  number.setAttribute("aria-hidden", "true");
  label.textContent = definition.title;
  step.append(number, label);
  li.append(step);
  byId("section-list").append(li);
  step.addEventListener("click", () => showSection(definition.key));

  const section = {
    ...definition, position: index + 1, panel, heading, step, number, input, referenceError,
    passage: null, requestId: 0, lookupTimer: null,
    passageBox: get(".passage"), passageLoading: get(".passage-loading"),
    passageReference: get(".passage-reference"), passageVersion: get(".passage-version"),
    passageText: get(".passage-text"),
    song: null, songChoose, songError, songClear: get(".song-clear"),
    songTitle: get(".song-title"), songCategory: get(".song-category"),
  };
  input.addEventListener("input", () => {
    resetReference(section);
    updateProgress();
    if (/\d\s*$/.test(input.value)) {
      section.lookupTimer = setTimeout(() => lookupReference(section), 450);
    }
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      lookupReference(section, true);
    }
  });
  get(".cite-search").addEventListener("click", () => lookupReference(section, true));
  songChoose.addEventListener("click", () => openSongDialog(section));
  section.songClear.addEventListener("click", () => {
    selectSong(section, null);
    songChoose.focus();
  });

  const previous = get(".previous");
  previous.disabled = index === 0;
  previous.addEventListener("click", () => showSection(definitions[index - 1].key));
  get(".next").addEventListener("click", () => showSection(definitions[index + 1]?.key || closingKey));
  if (definition.key === "intercesion") {
    get(".editor-footer").before(byId("prayers-template").content.cloneNode(true));
  }
  byId("panels").prepend(panel);
  sections.set(section.key, section);
}

const normalize = (value) => value.normalize("NFD").toLowerCase().replace(/[\u0300-\u036f]/g, "");

function renderSongs() {
  const terms = normalize(byId("song-query").value.trim()).split(/\s+/).filter(Boolean);
  const category = songDialog.querySelector("input[name=song-filter]:checked").value;
  const matching = songs.filter((song) =>
    (!category || song.category === category) && terms.every((term) => normalize(song.title).includes(term)));
  byId("song-result-label").textContent = matching.length > 80
    ? matching.length + " resultados. Escribe un nombre o número para acotar la búsqueda."
    : matching.length ? matching.length + (matching.length === 1 ? " resultado" : " resultados")
      : songs.length ? "No hay cantos con ese filtro." : "El banco no contiene presentaciones PPTX.";
  const items = matching.slice(0, 80).map((song) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    const title = document.createElement("span");
    const kind = document.createElement("span");
    const selected = songSection.song?.id === song.id;
    button.type = "button";
    button.dataset.selected = String(selected);
    if (selected) button.setAttribute("aria-label", song.title + ", " + categoryLabels[song.category] + ", seleccionado");
    title.textContent = song.title;
    kind.className = "help";
    kind.textContent = categoryLabels[song.category];
    button.append(title, kind);
    button.addEventListener("click", () => {
      selectSong(songSection, song);
      songDialog.close();
    });
    li.append(button);
    return li;
  });
  byId("song-results").replaceChildren(...items);
}

async function openSongDialog(section) {
  const number = ++songRequest;
  songs = null;
  songSection = section;
  byId("song-dialog-title").textContent = "Elegir canto · " + section.title;
  byId("song-query").value = "";
  songDialog.querySelector('input[name="song-filter"][value=""]').checked = true;
  byId("song-results").replaceChildren();
  byId("song-result-label").textContent = "Cargando el banco de cantos…";
  songDialog.showModal();
  try {
    const result = await request("list_songs");
    if (number !== songRequest || !songDialog.open) return;
    if (!result.ok) throw new Error(result.message);
    songs = result.data;
    renderSongs();
  } catch (error) {
    if (number === songRequest) byId("song-result-label").textContent = error.message;
  }
}

function recurringData() {
  return {
    prayers: byId("prayers").value,
    announcements: byId("announcements").value,
    farewell: byId("farewell").value,
  };
}

function draft() {
  const entries = {};
  for (const section of sections.values()) {
    entries[section.key] = { reference: section.input.value, song_id: section.song?.id || "" };
  }
  return { title: byId("title").value, date: byId("date").value, sections: entries, ...recurringData() };
}

function showFormErrors(result) {
  const errors = result.errors || {};
  showNotice(errors.form || result.message, true);
  let firstField = null;
  for (const id of ["title", "date"]) {
    setError(byId(id), byId(id + "-error"), errors[id]);
    if (errors[id] && !firstField) firstField = { element: byId(id) };
  }
  for (const section of sections.values()) {
    const referenceError = errors["sections." + section.key + ".reference"];
    const songError = errors["sections." + section.key + ".song_id"];
    if (referenceError) setError(section.input, section.referenceError, referenceError);
    if (songError) setError(section.songChoose, section.songError, songError);
    if (!firstField && (referenceError || songError)) {
      firstField = { key: section.key, element: referenceError ? section.input : section.songChoose };
    }
  }
  updateProgress();
  if (firstField?.key) showSection(firstField.key, false);
  firstField?.element.focus();
}

async function exportProgram(event) {
  event.preventDefault();
  if (exportButton.disabled) return;
  exportButton.disabled = true;
  exportButton.textContent = "Generando…";
  showNotice("Ensamblando la presentación…");
  try {
    const result = await request("generate", draft());
    if (!result.ok) showFormErrors(result);
    else if (result.data.cancelled) showNotice("");
    else showNotice("Presentación lista · " + result.data.filename);
  } catch (error) {
    showNotice("No se pudo generar la presentación. " + error.message, true);
  } finally {
    exportButton.disabled = false;
    exportButton.textContent = "Generar PPTX";
  }
}

function showReview() {
  const values = draft();
  const title = document.createElement("strong");
  title.textContent = values.title.trim() || "Portada pendiente";
  const date = values.date ? new Intl.DateTimeFormat("es-PE", { dateStyle: "long" })
    .format(new Date(values.date + "T00:00:00")) : "Fecha pendiente";
  const coverDate = document.createElement("p");
  coverDate.textContent = date;
  coverDate.className = "help";
  byId("review-cover").replaceChildren(title, coverDate);
  const items = [];
  for (const section of sections.values()) {
    const item = document.createElement("li");
    const heading = document.createElement("button");
    heading.type = "button";
    heading.textContent = section.title;
    heading.addEventListener("click", () => {
      reviewDialog.close();
      showSection(section.key);
    });
    const details = document.createElement("p");
    details.className = "help";
    const citation = section.passage?.reference || "Cita por verificar";
    const prayerCount = section.key === "intercesion"
      ? " · Pedidos: " + countLines(values.prayers) : "";
    details.textContent = citation + " · " + (section.song?.title || "Canto pendiente") + prayerCount;
    item.append(heading, details);
    items.push(item);
  }
  byId("review-steps").replaceChildren(...items);
  byId("review-closing").textContent = "Anuncios: " + countLines(values.announcements) +
    " · Despedida: " + (values.farewell.trim() || "Bendiciones");
  reviewDialog.showModal();
}

function countLines(value) {
  return value.split(/\r?\n/).filter((line) => line.trim()).length;
}

async function saveRecurring() {
  const button = byId("save-recurring");
  const status = byId("recurring-status");
  button.disabled = true;
  status.textContent = "Guardando…";
  try {
    const result = await request("save_recurring", recurringData());
    status.textContent = result.ok ? "Contenido recurrente guardado." : result.message;
  } catch (error) {
    status.textContent = "No se pudo guardar el contenido recurrente.";
  } finally {
    button.disabled = false;
  }
}

async function loadExample(example) {
  const button = byId("load-example");
  button.disabled = true;
  try {
    const result = await request("list_songs");
    if (!result.ok) throw new Error(result.message);
    const bySongId = new Map(result.data.map((song) => [song.id, song]));
    byId("title").value = example.title;
    byId("date").value = example.date;
    byId("prayers").value = example.prayers;
    byId("announcements").value = example.announcements;
    byId("farewell").value = example.farewell;
    showNotice("Ejemplo cargado. Puedes editar sus datos.");
    showSection(sections.keys().next().value, false);
    await Promise.all([...sections.values()].map((section) => {
      const entry = example.sections[section.key];
      section.input.value = entry.reference;
      selectSong(section, bySongId.get(entry.song_id) || null);
      return lookupReference(section);
    }));
  } catch (error) {
    showNotice("No se pudo cargar el ejemplo. " + error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function init() {
  const startup = byId("startup-message");
  try {
    const result = await request("bootstrap");
    if (!result.ok) throw new Error(result.message);
    const { sections: definitions, defaults, example, warning } = result.data;
    definitions.forEach(makeSection);
    for (const [key, value] of Object.entries(defaults)) byId(key).value = value;
    byId("progress").max = definitions.length;
    form.addEventListener("submit", exportProgram);
    for (const id of ["title", "date"]) {
      byId(id).addEventListener("input", () => setError(byId(id), byId(id + "-error")));
    }
    byId("closing-step").addEventListener("click", () => showSection(closingKey));
    byId("review-button").addEventListener("click", showReview);
    byId("save-recurring").addEventListener("click", saveRecurring);
    songDialog.addEventListener("input", () => { if (songs) renderSongs(); });
    songDialog.addEventListener("close", () => songSection.songChoose.focus());
    byId("song-query").addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        songDialog.close();
      }
    });
    for (const dialog of [songDialog, reviewDialog]) {
      dialog.querySelector(".dialog-close").addEventListener("click", () => dialog.close());
    }
    if (example) {
      const button = byId("load-example");
      button.hidden = false;
      button.addEventListener("click", () => loadExample(example));
    }
    showSection(definitions[0].key, false);
    updateProgress();
    startup.hidden = true;
    form.hidden = false;
    byId("review-button").disabled = false;
    exportButton.disabled = false;
    if (warning) showNotice(warning, true);
  } catch (error) {
    startup.textContent = "No se pudo cargar el formulario. " + error.message;
    startup.dataset.error = "true";
  }
}

init();
