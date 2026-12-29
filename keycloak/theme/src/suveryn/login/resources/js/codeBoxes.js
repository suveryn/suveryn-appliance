// The two-step code in boxes (suveryn-tracker#424; boards A05, A06 and A09): one text field, with a box per digit
// drawn over it. The field keeps the focus, the keyboard, pasting, autofill and its name for a screen reader; the
// boxes only show what it holds and where the next digit goes. The idea is input-otp's (MIT, made for React).
//
// The field's value holds one character per box. A digit erased in the middle leaves a space, so the digits after it
// stay in their boxes; the spaces go before the form is sent. Where the next digit goes is the field's own selection:
// the character of a filled or erased box, or the end of the value.
//
// Loaded by code-field.ftl right after the field, as a plain script, so that the boxes come with the page.
{
  const field = document.currentScript.previousElementSibling;
  const input = field.querySelector("input");
  const digits = Number(field.dataset.codeDigits);
  const boxes = document.createElement("span");
  boxes.className = "suv-code-boxes";
  boxes.setAttribute("aria-hidden", "true");
  for (let i = 0; i < digits; i++) {
    const box = document.createElement("span");
    if (i === digits / 2) box.className = "suv-code-second-half";
    boxes.append(box);
  }
  field.append(boxes);
  field.classList.add("suv-code");

  const onlyDigits = (text) => text.replace(/\D/g, "");
  let before; // the field as it was before the input that is being handled
  const remember = () => (before = { value: input.value, start: input.selectionStart, end: input.selectionEnd });

  /** The box the next digit goes in; when all are full, the last. */
  const current = () => Math.min(input.selectionStart, digits - 1);

  function draw() {
    const active = document.activeElement === input ? current() : -1;
    [...boxes.children].forEach((box, i) => {
      const digit = (input.value[i] ?? "").trim();
      box.textContent = digit;
      box.classList.toggle("suv-active", i === active);
      box.classList.toggle("suv-caret", i === active && !digit);
    });
    remember();
  }

  /** Puts the next digit in box `i`: selects what it holds, or goes to the end of the value. */
  function go(i) {
    const at = Math.max(0, Math.min(i, input.value.length));
    input.setSelectionRange(at, Math.min(at + 1, input.value.length));
    draw();
  }

  /** What the field holds after an input, one character per box, and the box to go to. */
  function result(typed, inputType) {
    const { value, start, end } = before;
    if (inputType.startsWith("delete")) {
      const at = input.selectionStart;
      const gone = value.length - typed.length;
      if (value.slice(0, at) + value.slice(at + gone) !== typed) return [onlyDigits(typed), digits];
      // Backspace on a box that is already empty goes on to the one before it
      const back = inputType === "deleteContentBackward" && !value.slice(at, at + gone).trim() && at > 0 ? 1 : 0;
      return [value.slice(0, at - back) + " ".repeat(gone + back) + value.slice(at + gone), at - back];
    }
    const tail = value.slice(end);
    const inserted = typed.startsWith(value.slice(0, start)) && typed.endsWith(tail) ? typed.slice(start, typed.length - tail.length) : typed;
    const code = onlyDigits(inserted);
    if (inserted === typed || code.length >= digits) return [code.slice(0, digits), digits]; // a whole code: pasted or filled in
    if (!code) return [value, start]; // a letter: nothing happens, also when a digit was selected
    return [value.slice(0, start) + code + value.slice(start + code.length), start + code.length];
  }

  input.addEventListener("beforeinput", remember);
  input.addEventListener("input", (event) => {
    const [value, next] = result(input.value, event.inputType ?? "");
    input.value = value.slice(0, digits).trimEnd();
    go(next);
  });

  // The arrow keys go from box to box. With a modifier they are the browser's.
  input.addEventListener("keydown", (event) => {
    if (event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return;
    const to = { ArrowLeft: current() - 1, ArrowRight: current() + 1, Home: 0, ArrowUp: 0, End: digits, ArrowDown: digits }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    go(to);
  });

  // A click goes to the box under it, or to the next empty one. The browser's own place for the cursor would be
  // between two characters of a text nobody sees.
  input.addEventListener("mousedown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    input.focus();
    const left = [...boxes.children].findLastIndex((box) => box.getBoundingClientRect().left <= event.clientX);
    go(Math.max(0, left));
  });

  // Reached with the Tab key the browser selects everything; the next digit goes in the first empty box.
  input.addEventListener("focus", () => {
    const empty = input.value.indexOf(" ");
    go(empty < 0 ? input.value.length : empty);
  });
  input.addEventListener("blur", draw);
  // A cursor between two digits, however it got there, becomes the digit after it. Selecting all stays possible.
  document.addEventListener("selectionchange", () => {
    if (document.activeElement !== input) return;
    if (input.selectionStart === input.selectionEnd && input.selectionStart < input.value.length) go(input.selectionStart);
    else draw();
  });

  input.form.addEventListener("submit", () => {
    input.value = onlyDigits(input.value);
  });
  window.addEventListener("pageshow", draw); // a page the browser brings back may hold a code
  draw();
}
