/* Grouped Moodle quiz DOM extraction script (Spanish & English, structural selectors).
 * Controlled strictly by the local Worker — never supplied by AI agents via MCP.
 * Adapted and generalized from MoodleSolver's QuizAPI DOM extraction logic (MIT License).
 */
(async () => {
  const cleanText = (s) => (s || "").replace(/[\s\u00a0\u200b\u200c]+/g, " ").trim();

  const parseTimerMs = () => {
    const el = document.querySelector("#quiz-time-left, #quiz-timer, .quiztimer, [class*=timeleft]");
    const raw = cleanText(el ? el.textContent : "");
    const text = raw || (document.body ? document.body.innerText : "");
    const hms = text.match(/(\d{1,2}):(\d{2}):(\d{2})/);
    if (hms) {
      return (Number(hms[1]) * 3600 + Number(hms[2]) * 60 + Number(hms[3])) * 1000;
    }
    const ms = text.match(/(?:Time left|Tiempo restante|Осталось)[^\d]*(\d{1,3}):(\d{2})/i);
    if (ms) {
      return (Number(ms[1]) * 60 + Number(ms[2])) * 1000;
    }
    return null;
  };

  const grabCanvasData = (canvas) => {
    try {
      return canvas.toDataURL("image/png");
    } catch (_err) {
      return null;
    }
  };

  const grabImageData = async (img) => {
    const src = img.getAttribute("src") || img.src || "";
    if (src.startsWith("data:")) {
      return { src, data_uri: src, alt: img.alt || "", width: img.naturalWidth || null, height: img.naturalHeight || null };
    }
    let dataUri = null;
    try {
      if (!img.complete) {
        await new Promise((resolve) => {
          const timer = setTimeout(resolve, 2500);
          img.onload = () => { clearTimeout(timer); resolve(); };
          img.onerror = () => { clearTimeout(timer); resolve(); };
        });
      }
      if (img.naturalWidth > 0 && img.naturalHeight > 0) {
        const c = document.createElement("canvas");
        c.width = img.naturalWidth;
        c.height = img.naturalHeight;
        c.getContext("2d").drawImage(img, 0, 0);
        dataUri = c.toDataURL("image/png");
      }
    } catch (_err) {
      // Cross-origin tainted canvas: worker will download via authenticated HTTPX.
      dataUri = null;
    }
    return {
      src: img.src || src,
      data_uri: dataUri,
      alt: img.alt || "",
      width: img.naturalWidth || null,
      height: img.naturalHeight || null,
    };
  };

  const extractQuestions = async () => {
    const queNodes = [...document.querySelectorAll(".que")];
    const results = [];
    for (let idx = 0; idx < queNodes.length; idx++) {
      const q = queNodes[idx];
      const qid = q.getAttribute("id") || q.getAttribute("data-question-id") || `q-${idx + 1}`;
      const qnoEl = q.querySelector(".info .no .qno, .info .no");
      const qno = cleanText(qnoEl ? qnoEl.textContent : "");
      const qtextEl = q.querySelector(".qtext");
      const qtextHtml = qtextEl ? qtextEl.innerHTML : "";
      const qtext = cleanText(qtextEl ? qtextEl.innerText : "");

      const stemImages = [];
      if (qtextEl) {
        for (const img of qtextEl.querySelectorAll("img")) {
          stemImages.push(await grabImageData(img));
        }
        for (const cv of qtextEl.querySelectorAll("canvas")) {
          const uri = grabCanvasData(cv);
          if (uri) stemImages.push({ src: uri, data_uri: uri, alt: "canvas", width: cv.width, height: cv.height });
        }
      }
      for (const bgImg of q.querySelectorAll(".ddarea img.dropbackground, .droparea img")) {
        if (!qtextEl || !qtextEl.contains(bgImg)) {
          stemImages.push(await grabImageData(bgImg));
        }
      }

      const answerEl = q.querySelector(".answer") || q.querySelector(".ablock") || q;
      const choiceInputs = [...answerEl.querySelectorAll("input[type=radio], input[type=checkbox]")]
        .filter((el) => !String(el.name || "").includes("clear") && !el.closest(".qtype_multichoice_clearchoice"));

      const options = [];
      for (let oi = 0; oi < choiceInputs.length; oi++) {
        const inp = choiceInputs[oi];
        const container = inp.closest(".r0, .r1, .d-flex, label, li, tr") || inp.parentElement;
        const labelEl = inp.id ? answerEl.querySelector(`label[for="${CSS.escape(inp.id)}"]`) : null;
        const targetEl = labelEl || container || inp.parentElement;
        const optImages = [];
        if (targetEl) {
          for (const img of targetEl.querySelectorAll("img")) {
            optImages.push(await grabImageData(img));
          }
        }
        options.push({
          index: oi,
          input_id: inp.id || "",
          input_name: inp.name || "",
          input_value: inp.value || "",
          input_type: inp.type || "radio",
          checked: Boolean(inp.checked),
          label: cleanText(targetEl ? targetEl.textContent : ""),
          html: targetEl ? targetEl.innerHTML : "",
          images: optImages,
        });
      }

      const textInputs = [...answerEl.querySelectorAll(
        "input[type=text], input[type=number], textarea"
      )]
        .filter((el) => !String(el.name || "").includes("sesskey"))
        .map((el, ti) => ({
          index: ti,
          id: el.id || "",
          name: el.name || "",
          value: el.value || "",
          input_type: el.tagName.toLowerCase() === "textarea" ? "textarea" : (el.type || "text"),
        }));

      const selects = [...answerEl.querySelectorAll("select")]
        .filter((s) => !s.closest(".othernav, #quiznav, .jumps-menu, nav"))
        .map((s, si) => {
          const row = s.closest("tr, .d-flex, li, p");
          const promptCell = row ? row.querySelector("td.text, .text, label") : null;
          return {
            index: si,
            id: s.id || "",
            name: s.name || "",
            prompt: cleanText(promptCell ? promptCell.textContent : ""),
            selected_value: s.value || "",
            selected_label: s.options[s.selectedIndex] ? cleanText(s.options[s.selectedIndex].textContent) : "",
            options: [...s.options].map((o) => ({ value: o.value || "", label: cleanText(o.textContent) })),
          };
        });

      const hasDragDrop = Boolean(q.querySelector(".draghome, .drag, .dropzone, .droppreview"));

      results.push({
        question_id: qid,
        question_number: qno,
        classes: q.className || "",
        html: q.outerHTML,
        qtext,
        qtext_html: qtextHtml,
        stem_images: stemImages,
        options,
        text_inputs: textInputs,
        selects,
        has_drag_drop: hasDragDrop,
      });
    }
    return results;
  };

  const navNext = document.querySelector("input[name=next], button[name=next], .mod_quiz-next-nav");
  const navPrev = document.querySelector("input[name=previous], button[name=previous], .mod_quiz-prev-nav");
  const navFinish = document.querySelector("input[name=finishattempt], button[name=finishattempt]");
  const navLinks = [...document.querySelectorAll(".qn_buttons a.qnbutton, #mod_quiz_navblock a.qnbutton")].map((a) => ({
    href: a.getAttribute("href") || "",
    title: a.getAttribute("title") || cleanText(a.textContent),
    current: a.classList.contains("thispage"),
    answered: a.classList.contains("answersaved") || a.classList.contains("complete"),
  }));

  const url = String(location.href || "");
  const attemptMatch = url.match(/[?&]attempt=(\d+)/);
  const pageMatch = url.match(/[?&]page=(\d+)/);
  const cmidMatch = url.match(/[?&]cmid=(\d+)/);

  return JSON.stringify({
    url,
    title: document.title || "",
    is_summary: url.includes("summary.php"),
    is_review: url.includes("review.php"),
    is_login: url.includes("login/index.php"),
    attempt_id: attemptMatch ? attemptMatch[1] : null,
    cmid: cmidMatch ? cmidMatch[1] : null,
    page: pageMatch ? Number(pageMatch[1]) : 0,
    remaining_ms: parseTimerMs(),
    navigation: {
      has_next: Boolean(navNext),
      next_label: cleanText(navNext ? (navNext.value || navNext.textContent) : ""),
      has_prev: Boolean(navPrev),
      has_finish: Boolean(navFinish),
      is_sequential: navLinks.length > 0 && navLinks.every((l) => !l.href || l.current),
      slots: navLinks,
    },
    questions: await extractQuestions(),
  });
})();
