/* The form where creators tell about themselves: city, languages, topics, style, past brand work, and whether brands may
   find them. It holds what is typed; app.js sends it and decides where the form is shown. The API checks everything
   again. What creators type is only ever set as text, never as HTML. */
window.PeachProfile = (function () {
  "use strict";

  var MOST = { languages: 5, topics: 8, brand_work: 5 };
  var FIRST_YEAR = 2005;
  // What to say when the API refuses a field: api.js knows the code, this knows the field
  var HINTS = {
    city: "Please check your city: up to 60 characters.",
    languages: "Pick up to 5 languages.",
    topics: "Each topic is a word or a few: 2 to 30 characters, up to 8 topics.",
    style: "Your line can be up to 160 characters.",
    brand: "Please add the brand's name, up to 60 characters.",
    url: "Paste the link of one Instagram post or Reel, or YouTube video or Short. Each post can be in the list once.",
    year: "Please pick the year.",
    discoverable_notice: "This page is out of date. Please reload it first."
  };

  var languages = [];
  var topics = [];
  var saved = ""; // the form as it was last saved, to know whether something changed
  var rows = 0; // numbers the brand rows, for their labels

  function el(id) { return document.getElementById(id); }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function button(text, label, onClick) {
    var node = make("button", "pc-tool-btn pc-tool-btn--sm", text);
    node.type = "button";
    node.setAttribute("aria-label", label);
    node.addEventListener("click", onClick);
    return node;
  }

  function languageName(code) {
    var option = el("language-add").querySelector('option[value="' + CSS.escape(code) + '"]');
    return option ? option.textContent : code;
  }

  /* ---- Languages and topics: a list, each with a button to take it out ----------------------------------------- */

  function drawPicked(list, picked, name, focus) {
    list.textContent = "";
    picked.forEach(function (value, i) {
      var item = make("li", "pc-picked");
      var remove = make("button", "pc-picked__x", "\u00d7");
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove " + name(value));
      remove.addEventListener("click", function () {
        picked.splice(i, 1);
        drawLists(focus);
        changed();
      });
      item.append(make("span", "", name(value) + (list.id === "languages" && i === 0 && picked.length > 1 ? " (main)" : "")), remove);
      list.append(item);
    });
    list.hidden = !picked.length;
  }

  function drawLists(focus) {
    drawPicked(el("languages"), languages, languageName, "language-add");
    drawPicked(el("topics"), topics, function (topic) { return topic; }, "topic-add");
    el("language-add").disabled = languages.length >= MOST.languages;
    el("topic-add").disabled = el("topic-button").disabled = topics.length >= MOST.topics;
    el("languages-count").textContent = languages.length + " of " + MOST.languages;
    el("topics-count").textContent = topics.length + " of " + MOST.topics;
    if (focus) el(focus).focus(); // the button that had it is gone
  }

  /** What is typed, also without pressing Add. Commas separate topics. */
  function addTopics() {
    el("topic-add").value.split(",").forEach(function (typed) {
      var topic = typed.replace(/^[\s#]+/, "").replace(/\s+/g, " ").trim().toLowerCase();
      if (topic && topics.indexOf(topic) === -1) topics.push(topic);
    });
    el("topic-add").value = "";
    drawLists();
  }

  /* ---- Past brand work -------------------------------------------------------------------------------------------- */

  function field(label, control, id) {
    var box = make("div", "pc-field");
    var text = make("label", "pc-lbl-text", label);
    control.id = text.htmlFor = id;
    box.append(text, control);
    return box;
  }

  function years(chosen) {
    var select = make("select", "pc-input");
    select.append(new Option("Year", ""));
    for (var year = new Date().getFullYear(); year >= FIRST_YEAR; year -= 1) select.append(new Option(year, year));
    select.value = chosen || "";
    return select;
  }

  function addBrand(entry) {
    var row = make("li", "pc-brand");
    var id = "brand-" + (rows += 1);
    var brand = make("input", "pc-input");
    var url = make("input", "pc-input");
    var year = years(entry && entry.year);
    var foot = make("div", "pc-brand__foot");
    brand.maxLength = 60;
    brand.value = entry ? entry.brand : "";
    brand.dataset.part = "brand";
    url.type = "text"; // "url" would refuse links without https://
    url.inputMode = "url";
    url.placeholder = "Link to your post, Reel, video or Short";
    url.autocapitalize = "none";
    url.spellcheck = false;
    url.value = entry ? entry.url : "";
    url.dataset.part = "url";
    year.dataset.part = "year";
    if (entry) foot.append(make("span", "pc-delta" + (entry.checked ? "" : " pc-delta--neutral"), entry.checked ? "Checked by peach club." : "Not checked yet"));
    foot.append(button("Remove", "Remove " + (entry ? entry.brand : "this brand"), function () {
      row.remove();
      countBrands();
      changed();
      el("brand-add").focus();
    }));
    row.append(field("Brand", brand, id), field("Link", url, id + "-link"), field("Year", year, id + "-year"), foot);
    el("brands").append(row);
    countBrands();
    return brand;
  }

  function countBrands() {
    var count = el("brands").children.length;
    el("brand-add").disabled = count >= MOST.brand_work;
    el("brands-count").textContent = count + " of " + MOST.brand_work;
  }

  /** Rows with nothing in them don't count. */
  function brandRows() {
    return Array.from(el("brands").children).filter(function (row) {
      return Array.from(row.querySelectorAll("[data-part]")).some(function (input) { return input.value.trim(); });
    });
  }

  /* ---- The whole form --------------------------------------------------------------------------------------------- */

  function read() {
    return {
      city: el("city").value.trim() || null,
      languages: languages.slice(),
      topics: topics.slice(),
      style: el("style").value.trim() || null,
      brand_work: brandRows().map(function (row) {
        function value(part) { return row.querySelector('[data-part="' + part + '"]').value.trim(); }
        return { brand: value("brand"), url: value("url"), year: Number(value("year")) };
      }),
      discoverable_notice: el("discoverable").checked ? el("discoverable").dataset.notice : null
    };
  }

  function typed() { return JSON.stringify([read(), el("topic-add").value.trim()]); }

  function changed() {
    el("style-count").textContent = el("style").value.length + " of 160";
    el("unsaved").hidden = typed() === saved;
  }

  /** Shows what is saved, and forgets what was typed. */
  function fill(profile) {
    languages = profile.languages.slice();
    topics = profile.topics.slice();
    el("city").value = profile.city || "";
    el("style").value = profile.style || "";
    el("topic-add").value = "";
    el("discoverable").checked = profile.discoverable;
    el("brands").textContent = "";
    profile.brand_work.forEach(addBrand);
    countBrands();
    drawLists();
    closeCities();
    unmark();
    saved = typed();
    changed();
  }

  function unmark() {
    el("profile").querySelectorAll("[aria-invalid]").forEach(function (input) { input.removeAttribute("aria-invalid"); });
  }

  /** The refused field, marked and in view. Returns what to say, or nothing if the error isn't about a field. */
  function explain(error, message) {
    var where = error.details || {};
    var row = brandRows()[where.entry];
    var input = row ? row.querySelector('[data-part="' + where.part + '"]')
      : { city: el("city"), languages: el("language-add"), topics: el("topic-add"), style: el("style") }[where.field];
    if (input) {
      input.setAttribute("aria-invalid", "true");
      input.focus();
    }
    return error.code === "contact_details" ? message : HINTS[row ? where.part : where.field];
  }

  /** Called with what to send. Checks nothing the API doesn't check too. */
  function onSave(send) {
    el("profile").addEventListener("submit", function (event) {
      event.preventDefault();
      addTopics();
      changed();
      unmark();
      send(read());
    });
  }

  /* ---- City search dropdown (opens only after 3+ letters, PeachClub theme) ------------------------------------ */

  var cityInput = el("city");
  var cityList = el("city-list");
  var allCities = Array.from(el("cities").options).map(function (opt) { return opt.value; });
  var cityMatches = [];
  var cityActive = -1;

  function closeCities() {
    cityMatches = [];
    cityActive = -1;
    cityList.hidden = true;
    cityList.textContent = "";
    cityInput.setAttribute("aria-expanded", "false");
    cityInput.removeAttribute("aria-activedescendant");
  }

  function highlightCity(index) {
    cityActive = index;
    Array.from(cityList.querySelectorAll('[role="option"]')).forEach(function (node, i) {
      var on = i === index;
      node.classList.toggle("is-active", on);
      node.setAttribute("aria-selected", String(on));
      if (on) {
        cityInput.setAttribute("aria-activedescendant", node.id);
        node.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function chooseCity(value) {
    cityInput.value = value;
    closeCities();
    changed();
  }

  function updateCityDropdown() {
    var query = cityInput.value.trim().toLowerCase();
    if (query.length < 3) {
      closeCities();
      return;
    }
    var starts = [];
    var contains = [];
    allCities.forEach(function (name) {
      var lower = name.toLowerCase();
      if (lower.indexOf(query) === 0) starts.push(name);
      else if (lower.indexOf(query) !== -1) contains.push(name);
    });
    cityMatches = starts.concat(contains);
    cityActive = -1;
    cityList.textContent = "";
    if (!cityMatches.length) {
      var empty = make("li", "pc-combo__empty", "No matching city found");
      empty.setAttribute("role", "presentation");
      cityList.append(empty);
    } else {
      cityMatches.forEach(function (name, i) {
        var item = make("li", "pc-combo__item", name);
        item.id = "city-opt-" + i;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", "false");
        item.addEventListener("mousedown", function (event) {
          event.preventDefault(); // pick before blur closes the list
          chooseCity(name);
        });
        item.addEventListener("mouseenter", function () { highlightCity(i); });
        cityList.append(item);
      });
    }
    cityList.hidden = false;
    cityInput.setAttribute("aria-expanded", "true");
  }

  cityInput.addEventListener("input", updateCityDropdown);
  cityInput.addEventListener("blur", closeCities);
  cityInput.addEventListener("keydown", function (event) {
    if (cityList.hidden || !cityMatches.length) {
      if (event.key === "Escape") closeCities();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      highlightCity((cityActive + 1) % cityMatches.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      highlightCity(cityActive <= 0 ? cityMatches.length - 1 : cityActive - 1);
    } else if (event.key === "Enter" && cityActive >= 0) {
      event.preventDefault();
      chooseCity(cityMatches[cityActive]);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeCities();
    }
  });

  el("profile").addEventListener("input", changed);
  el("profile").addEventListener("change", changed);
  el("language-add").addEventListener("change", function () {
    var code = el("language-add").value;
    if (code && languages.indexOf(code) === -1) languages.push(code);
    el("language-add").value = "";
    drawLists();
    changed();
  });
  el("topic-button").addEventListener("click", function () {
    addTopics();
    changed();
    el("topic-add").focus();
  });
  el("topic-add").addEventListener("keydown", function (event) {
    if (event.key !== "Enter" || event.isComposing || !el("topic-add").value.trim()) return;
    event.preventDefault(); // add the topic; Enter in an empty field saves
    addTopics();
    changed();
  });
  el("brand-add").addEventListener("click", function () { addBrand().focus(); });

  return { fill: fill, onSave: onSave, explain: explain, languageName: languageName };
})();
