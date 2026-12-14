// Only this static document is compiled. All external content arrives as data.
#let doc = json(bytes(sys.inputs.document))
#let article = doc.style == "latex"
#let report = doc.style == "informe"
#let accent = if article { black } else if report { rgb("#205687") } else { rgb("#76323e") }
#let ink = if article { black } else if report { rgb("#153552") } else { rgb("#251d21") }
#let rule = line(length: 100%, stroke: 0.75pt + accent)
#set page(paper: "us-letter", margin: (x: 1in, y: 0.95in))
#set text(lang: "es", font: if report { ("Carlito", "Liberation Sans", "DejaVu Sans", "Libertinus Serif") } else { "Libertinus Serif" }, size: if article { 11pt } else { 12pt }, fill: ink)
#if doc.cover {
  if report {
    text(11pt, fill: accent, weight: "bold", upper(doc.course))
    rule
    v(1fr)
    text(17pt, fill: accent)[Informe]
    parbreak()
    text(36pt, weight: "bold", doc.title)
    v(2fr)
    rule
    text(13pt, fill: accent, doc.course)
  } else {
    align(center)[
      #text(16pt, weight: "bold", fill: accent, upper(doc.course))
      #v(1fr)
      #text(18pt, fill: accent)[◆]
      #v(12pt)
      #text(30pt, weight: "bold", doc.title)
      #v(12pt)
      #line(length: 18%, stroke: 1pt + accent)
      #v(1.5fr)
    ]
  }
  pagebreak()
}
#set page(
  header: if not article { [#text(9pt, fill: accent, upper(doc.course)) #rule] },
  footer: context align(if article { center } else { right }, text(10pt, fill: accent, counter(page).display())),
)
#if article {
  align(center)[
    #text(21pt, doc.title)
    #v(6pt)
    #text(13pt, doc.course)
  ]
} else {
  text(25pt, weight: "bold", doc.title)
}
#set par(justify: article, leading: 0.65em)
#for block in doc.blocks {
  if block.kind == "heading" {
    heading(level: 1, text(if article { 15pt } else { 16pt }, fill: accent, weight: "bold", block.value))
  } else if block.kind == "table" {
    let rows = block.value
    let n = rows.first().len()
    set text(size: 10pt)
    table(
      columns: (1fr,) * n,
      stroke: none,
      inset: 6pt,
      fill: (_, y) => if article { none } else if y == 0 { if report { accent } else { rgb("#f1e7e8") } } else if calc.even(y) { accent.lighten(93%) },
      table.hline(stroke: if article { 0.7pt } else { none }),
      table.header(..rows.first().map(it => text(weight: "bold", fill: if report { white } else { accent }, it))),
      table.hline(stroke: if article { 0.4pt } else { none }),
      ..rows.slice(1).flatten(),
      table.hline(stroke: 0.6pt + accent),
    )
  } else {
    par(text(block.value))
  }
}
