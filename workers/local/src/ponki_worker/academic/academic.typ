// Only this static document is compiled. All external content arrives as data.
#let doc = json(bytes(sys.inputs.document))
#let article = doc.style == "latex"
#let report = doc.style == "informe"
#let word = doc.style == "word"
#let minimal = doc.style == "minimalista"
#let tech = doc.style == "tecnico"
#let simple = word or minimal
#let classic = ("academico", "laboratorio", "ejercicios").contains(doc.style)
#let tech_sans = ("Liberation Sans", "Arial", "Arimo", "Helvetica")
#let tech_mono = ("Liberation Mono", "Courier New", "Cousine", "DejaVu Sans Mono")
#let accent = if classic {
  (academico: rgb("#1f385c"), laboratorio: rgb("#14544f"), ejercicios: rgb("#4d3863")).at(doc.style)
} else if word { rgb("#2f5496") } else if minimal { rgb("#252525") } else if article or tech { black } else if report { rgb("#205687") } else { rgb("#76323e") }
#let ink = if article or simple or tech { black } else if report { rgb("#153552") } else { rgb("#251d21") }
#let rule = line(length: 100%, stroke: 0.75pt + accent)
#let page_top = if tech { 44pt } else { 0.95in }
#set page(
  paper: "us-letter",
  margin: if tech { (top: page_top, bottom: 48pt, left: 51pt, right: 51pt) } else { (x: 1in, y: page_top) },
  fill: if tech { rgb("#FFFFFF") } else { auto },
)
#set text(
  lang: "es",
  font: if tech { tech_sans } else if report or simple or classic { ("Aptos", "Calibri", "Carlito", "Liberation Sans", "DejaVu Sans", "Libertinus Serif") } else { "Libertinus Serif" },
  size: if classic { 10pt } else if article or simple or tech { 11pt } else { 12pt },
  fill: ink,
)
#show: body => if tech {
  set text(top-edge: 11pt, bottom-edge: -3.2pt)
  set list(marker: [•], indent: 12pt, body-indent: 6pt, spacing: 3pt)
  set enum(numbering: "1.", indent: 12pt, body-indent: 6pt, spacing: 3pt)
  set raw(theme: none)
  body
} else {
  body
}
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
#let tech_org_prefixes = ("Universidad: ", "Facultad: ", "Escuela: ", "Carrera: ")
#let tech_strip_org(line) = {
  for p in tech_org_prefixes {
    if line.starts-with(p) { return line.slice(p.len()) }
  }
  none
}
#let tech_org = doc.profile.map(tech_strip_org).filter(it => it != none)
#let tech_meta = doc.profile.filter(it => tech_strip_org(it) == none)
#let tech_format_meta(line) = {
  let pos = line.position(": ")
  if pos != none {
    [#strong(line.slice(0, pos + 1)) #text(line.slice(pos + 2))]
  } else {
    text(line)
  }
}
#if doc.cover {
  if tech {
    if tech_org.len() > 0 {
      for item in tech_org {
        block(above: 0pt, below: 7pt, text(size: 12pt, item))
      }
    }
    v(1fr)
    if doc.course != "" {
      text(13pt, doc.course)
      parbreak()
    }
    text(24pt, weight: "bold", doc.title)
    if tech_meta.len() > 0 {
      v(18pt)
      for item in tech_meta {
        block(above: 0pt, below: 7pt, text(size: 12pt, tech_format_meta(item)))
      }
    }
    v(1.6fr)
  } else if simple or classic {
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
#let tech_footer = if doc.course != "" { "PonkiOS | " + doc.course } else { "PonkiOS" }
#set page(
  header: if not article and not simple and not tech { [#text(9pt, fill: accent, upper(doc.course)) #rule] },
  footer: if not word and not tech { context align(if article { center } else { right }, text(10pt, fill: accent, if classic { [Página #counter(page).display()] } else { counter(page).display() })) },
  foreground: if tech {
    context {
      set text(font: tech_sans, fill: black, size: 9pt, top-edge: 9pt, bottom-edge: 0pt)
      place(bottom + left, dx: 45pt, dy: -24pt, text(tech_footer))
      place(bottom + right, dx: -45pt, dy: -24pt, counter(page).display("1"))
    }
  },
)
#if tech {
  if not doc.cover and tech_org.len() > 0 {
    for item in tech_org {
      block(above: 0pt, below: 7pt, text(size: 11pt, item))
    }
  }
  block(
    above: if not doc.cover and tech_org.len() > 0 { 4pt } else { 0pt },
    below: 8pt,
    sticky: true,
    text(size: 15pt, weight: "bold", top-edge: 15pt, bottom-edge: -4pt, doc.title),
  )
  if not doc.cover and tech_meta.len() > 0 {
    for item in tech_meta {
      block(above: 0pt, below: 7pt, text(size: 11pt, tech_format_meta(item)))
    }
    v(4pt)
  }
} else if minimal {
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
#if not doc.cover and not tech {
  if article { align(center, details) } else { details }
}
#show: body => if tech {
  set par(leading: 0pt, spacing: 7pt, justify: false, first-line-indent: 0pt)
  body
} else {
  set par(justify: article, leading: if word { 0.55em } else { 0.65em })
  body
}
// Render only known formatting. Raw strings never become executable markup.
#let render(node) = {
  let kind = node.kind
  let value = node.value
  if kind == "text" {
    text(value)
  } else if kind == "code_inline" {
    if tech {
      text(font: tech_mono, size: 9.1pt, top-edge: 9.1pt, bottom-edge: -2.4pt, raw(value))
    } else {
      raw(value)
    }
  } else if kind == "fence" or kind == "code_block" {
    if tech {
      block(above: 3pt, below: 8pt, breakable: true)[
        #set text(font: tech_mono, size: 9.1pt, top-edge: 9.1pt, bottom-edge: -2.4pt)
        #set par(leading: 0pt, spacing: 0pt, justify: false)
        #let lines = value.trim("\n", at: end).split("\n")
        #for (i, ln) in lines.enumerate() {
          raw(if ln == "" { " " } else { ln }, block: false)
          if i < lines.len() - 1 { linebreak() }
        }
      ]
    } else {
      block(width: 100%, inset: 9pt, fill: rgb("#f3f4f5"), radius: 2pt, breakable: true)[
        #set par(justify: false, leading: 0.45em)
        #raw(value.trim("\n", at: end), block: true)
      ]
    }
  } else if kind == "diagram_svg" {
    // A tall diagram shrinks to fit the rest of the page while it stays readable. Otherwise it
    // would jump to the next one and leave this one almost blank.
    layout(area => context {
      let drawing = image(bytes(value))
      let natural = measure(drawing)
      let fit = calc.min(1, area.width / natural.width, area.height * 0.92 / natural.height)
      // Measured where the text before it ends: its own position already includes the jump.
      let before = query(selector(<before-diagram>).before(here()))
      let used = if before.len() > 0 { before.last().location().position().y - page_top } else { 0pt }
      let left = area.height - used - 60pt // room for its heading and the space around it
      let remaining = calc.min(1, area.width / natural.width, left / natural.height)
      let scale = if remaining >= fit * 0.6 { calc.min(fit, remaining) } else { fit }
      align(center, block(
        above: 6pt, below: 8pt, breakable: false,
        image(bytes(value), width: natural.width * scale),
      ))
    })
  } else if kind == "hardbreak" or kind == "softbreak" {
    linebreak()
  } else if kind == "hr" {
    rule
  } else if kind == "table" {
    let rows = value
    let n = rows.first().len()
    if tech {
      block(above: 0pt, below: 7pt)[
        #set text(size: 10pt, top-edge: 10pt, bottom-edge: -2.3pt)
        #set par(leading: 0pt, spacing: 0pt)
        #table(
          columns: (1fr,) * n,
          stroke: 0.5pt + black,
          fill: none,
          align: left + top,
          inset: (left: 6pt, right: 6pt, top: 5pt, bottom: 5pt),
          table.header(..rows.first().map(it => strong(render(it)))),
          ..rows.slice(1).flatten().map(render),
        )
      ]
    } else {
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
    }
  } else if kind == "bullet_list" {
    list(..value.map(render))
  } else if kind == "ordered_list" {
    enum(start: node.start, ..value.map(render))
  } else {
    let body = value.map(render).join([])
    if kind == "heading" {
      if tech {
        block(above: 7pt, below: 5pt, sticky: true, text(size: 12pt, weight: "bold", top-edge: 12pt, bottom-edge: -3pt, body))
      } else {
        let size = if minimal { 12pt } else if classic { 13pt } else if article { 15pt } else { 16pt }
        heading(level: 1, text(size, fill: accent, weight: if word { "regular" } else { "bold" }, body))
      }
    } else if kind == "equation" {
      if tech {
        align(center, block(above: 7pt, below: 7pt, text(font: ("New Computer Modern Math", "Libertinus Serif"), size: 11pt, body)))
      } else {
        align(center, text(font: "Libertinus Serif", size: 13pt, body))
      }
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
#for (i, node) in doc.blocks.enumerate() {
  render(node)
  // An empty block stays on this page; bare metadata would travel with the diagram.
  let next = doc.blocks.slice(i + 1).find(it => it.kind != "heading")
  if node.kind != "heading" and next != none and next.kind == "diagram_svg" {
    block(height: 0pt, above: 0pt, below: 0pt)[#metadata(none) <before-diagram>]
  }
}
