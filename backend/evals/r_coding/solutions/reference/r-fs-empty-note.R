solve <- function(d) {
  note <- trimws(d$note)
  keep <- !is.na(note) & nchar(note) > 0
  data.frame(id = d$id[keep], note = note[keep], width = nchar(note[keep]), stringsAsFactors = FALSE)
}
