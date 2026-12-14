// Only this static document is compiled. All external content arrives as data.
#let doc = json(bytes(sys.inputs.document))
#let article = doc.style == "latex"
#let report = doc.style == "informe"
#let word = doc.style == "word"
#let minimal = doc.style == "minimalista"
#let simple = word or minimal
#let classic = ("academico", "laboratorio", "ejercicios").contains(doc.style)
#let accent = if classic {
  (academico: rgb("#1f385c"), laboratorio: rgb("#14544f"), ejercicios: rgb("#4d3863")).at(doc.style)
} else if word { rgb("#2f5496") } else if minimal { rgb("#252525") } else if article { black } else if report { rgb("#205687") } else { rgb("#76323e") }
#let ink = if article or simple { black } else if report { rgb("#153552") } else { rgb("#251d21") }
#let rule = line(length: 100%, stroke: 0.75pt + accent)
#set page(paper: "us-letter", margin: (x: 1in, y: 0.95in))
#set text(lang: "es", font: if report or simple or classic { ("Aptos", "Calibri", "Carlito", "Liberation Sans", "DejaVu Sans", "Libertinus Serif") } else { "Libertinus Serif" }, size: if classic { 10pt } else if article or simple { 11pt } else { 12pt }, fill: ink)
#let details = if doc.profile.len() > 0 {
  block(above: 10pt, below: 10pt)[
    #set text(size: if doc.cover { 12pt } else { 10.5pt }, fill: if minimal { rgb("#525252") } else { ink })
    #if minimal and not doc.cover {
      doc.profile.join("  ·  ")
    } else {
      doc.profile.join(linebreak())
    }
  ]
}
#if doc.cover {
  if simple or classic {
    v(1fr)
    text(14pt, fill: accent, doc.course)
    parbreak()
    text(28pt, weight: "bold", doc.title)
    v(18pt)
    details
    v(1.6fr)
  } else if report {
    text(11pt, fill: accent, weight: "bold", upper(doc.course))
    rule
    v(1fr)
    text(17pt, fill: accent)[Informe]
    parbreak()
    text(36pt, weight: "bold", doc.title)
    v(2fr)
    rule
    if doc.profile.len() > 0 { details } else { text(13pt, fill: accent, doc.course) }
  } else {
    align(center)[
      #text(16pt, weight: "bold", fill: accent, upper(doc.course))
      #v(1fr)
      #text(18pt, fill: accent)[◆]
      #v(12pt)
      #text(30pt, weight: "bold", doc.title)
      #v(12pt)
      #line(length: 18%, stroke: 1pt + accent)
      #v(18pt)
      #details
      #v(1.5fr)
    ]
  }
  pagebreak()
}
#set page(
  header: if not article and not simple { [#text(9pt, fill: accent, upper(doc.course)) #rule] },
  footer: if not word { context align(if article { center } else { right }, text(10pt, fill: accent, if classic { [Página #counter(page).display()] } else { counter(page).display() })) },
)
#if minimal {
  text(9pt, fill: rgb("#595959"), tracking: 0.09em, upper(doc.course))
  parbreak()
  text(font: "Libertinus Serif", size: 25pt, doc.title)
} else if word {
  text(26pt, fill: rgb("#17365d"), doc.title)
  parbreak()
  text(12pt, fill: rgb("#595959"), doc.course)
} else if article {
  align(center)[
    #text(21pt, doc.title)
    #v(6pt)
    #text(13pt, doc.course)
  ]
} else {
  text(if classic { 20pt } else { 25pt }, weight: "bold", fill: if classic { accent } else { ink }, doc.title)
}
#if not doc.cover {
  if article { align(center, details) } else { details }
}
#set par(justify: article, leading: if word { 0.55em } else { 0.65em })
// Render only known formatting. Raw strings never become executable markup.
#let render(node) = {
  let kind = node.kind
  let value = node.value
  if kind == "text" {
    text(value)
  } else if kind == "code_inline" {
    raw(value)
  } else if kind == "fence" or kind == "code_block" {
    block(width: 100%, inset: 9pt, fill: rgb("#f3f4f5"), radius: 2pt, breakable: true)[
      #set par(justify: false, leading: 0.45em)
      #raw(value.trim("\n", at: end), block: true)
    ]
  } else if kind == "hardbreak" or kind == "softbreak" {
    linebreak()
  } else if kind == "hr" {
    rule
  } else if kind == "table" {
    let rows = value
    let n = rows.first().len()
    set text(size: 10pt)
    table(
      columns: (1fr,) * n,
      stroke: if word { 0.45pt + black } else { none },
      inset: 6pt,
      fill: (_, y) => if article or simple { none } else if y == 0 { if report { accent } else { accent.lighten(90%) } } else if calc.even(y) { accent.lighten(95%) },
      table.hline(stroke: if article { 0.7pt } else if word { 0.45pt } else { none }),
      table.header(..rows.first().map(it => text(weight: "bold", fill: if report { white } else if word { black } else { accent }, render(it)))),
      table.hline(stroke: if article or simple { 0.45pt } else { none }),
      ..rows.slice(1).flatten().map(render),
      table.hline(stroke: if word { 0.45pt } else { 0.6pt + accent }),
    )
  } else if kind == "bullet_list" {
    list(..value.map(render))
  } else if kind == "ordered_list" {
    enum(start: node.start, ..value.map(render))
  } else {
    let body = value.map(render).join([])
    if kind == "heading" {
      let size = if minimal { 12pt } else if classic { 13pt } else if article { 15pt } else { 16pt }
      heading(level: 1, text(size, fill: accent, weight: if word { "regular" } else { "bold" }, body))
    } else if kind == "equation" {
      align(center, text(font: "Libertinus Serif", size: 13pt, body))
    } else if kind == "paragraph" {
      par(body)
    } else if kind == "strong" {
      strong(body)
    } else if kind == "em" {
      emph(body)
    } else if kind == "s" {
      strike(body)
    } else if kind == "blockquote" {
      block(inset: (left: 10pt), stroke: (left: 1pt + accent), body)
    } else {
      body
    }
  }
}
#for node in doc.blocks { render(node) }
