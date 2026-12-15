# Nine r-new-* tasks from the same 2026-11-18 batch, kept so `--archive-check` can re-judge every archived
# R cell. They are already-run questions and are not part of the r-few-shot-ab suite.
fixture <- c(fixture, list(
  `r-new-limits` = list(
    test(list(frame(code=c('x','y','x','b','c','d'),level=c(12,10,13,NA,Inf,2))),frame(code=c('x','x'),excess=c(2,3))),
    test(list(frame(code=c('z','a'),level=c(NA,9))),frame(code=character(),excess=numeric())),
    test(list(frame(code=character(),level=numeric())),frame(code=character(),excess=numeric()))),
  `r-new-review` = list(
    test(list(frame(sample=c('q','x','a','b','y','z'),baseline=c(8,2,2,Inf,NA,4),measured=c(5,7,4,5,8,1))),frame(sample=c('q','x','z'),delta=c(-3,5,-3),review=c(TRUE,TRUE,TRUE))),
    test(list(frame(sample=c('a','b'),baseline=c(10,NA),measured=c(12,99))),frame(sample=character(),delta=numeric(),review=logical())),
    test(list(frame(sample=character(),baseline=numeric(),measured=numeric())),frame(sample=character(),delta=numeric(),review=logical()))),
  `r-new-groups` = list(
    test(list(frame(site=c('b','b','a','a','c','d','c'),signal=c(9,NA,2,10,Inf,4,3),ok=c(FALSE,NA,TRUE,TRUE,TRUE,NA,TRUE))),frame(site=c('a','b','c','d'),n_good=c(2,0,1,0),median_signal=c(6,NA,3,NA))),
    test(list(frame(site=c('z','x'),signal=c(NA,Inf),ok=c(TRUE,TRUE))),frame(site=c('x','z'),n_good=c(0,0),median_signal=c(NA_real_,NA_real_))),
    test(list(frame(site=character(),signal=numeric(),ok=logical())),frame(site=character(),n_good=integer(),median_signal=numeric()))),
  `r-new-warehouse` = list(
    test(list(frame(depot=c('a','b','a','a','c','other'),units=c(NA,NA,0,3,0,120)),c('c','b','z','a')),frame(depot=c('c','b','z','a'),observed=c(1,0,0,2),total=c(0,NA,0,3))),
    test(list(frame(depot=character(),units=numeric()),c('B','A')),frame(depot=c('B','A'),observed=c(0,0),total=c(0,0))),
    test(list(frame(depot=c('A','Z'),units=c(NA,6)),c('A','B')),frame(depot=c('A','B'),observed=c(0,0),total=c(NA,0)))),
  `r-new-score` = list(
    test(list(frame(course=c('b','a','a','a','a','c','b','a'),earned=c(2,3,1,-1,NA,Inf,5,0),possible=c(0,10,2,1,7,8,4,3))),frame(course=c('a','b','c'),n_valid=c(3,0,0),ratio=c(4/15,NA,NA))),
    test(list(frame(course=c('x','x','y'),earned=c(1,3,2),possible=c(NA,3,Inf))),frame(course=c('x','y'),n_valid=c(1,0),ratio=c(1,NA))),
    test(list(frame(course=character(),earned=numeric(),possible=numeric())),frame(course=character(),n_valid=integer(),ratio=numeric()))),
  `r-new-valid` = list(
    test(list(frame(station=c('b','b','c','a','c','a','z'),reading=c(NA,Inf,9,3,2,NaN,7)),c('c','d','b','a')),frame(station=c('c','d','b','a'),records=c(2,0,2,2),spread=c(7,0,NA,0))),
    test(list(frame(station=character(),reading=numeric()),c('z','a')),frame(station=c('z','a'),records=c(0,0),spread=c(0,0))),
    test(list(frame(station='a',reading=1),character()),frame(station=character(),records=integer(),spread=numeric()))),
  `r-new-visits` = list(
    test(list(frame(day=d(c('2024-03-03','2024-02-28','2024-02-28','2024-03-01')),reading=c(8,2,6,4))),frame(day=d(c('2024-03-02','2024-03-03')),avg4=c(2.5,3))),
    test(list(frame(day=d(c('2024-01-01','2024-01-04')),reading=c(4,8))),frame(day=d('2024-01-04'),avg4=3)),
    test(list(frame(day=d(c('2024-01-01','2024-01-03')),reading=c(1,8))),frame(day=empty_date,avg4=numeric()))),
  `r-new-alignment` = list(
    test(list(frame(index=c(14,10,15,12,11,13),count=c(6,1,8,3,2,4))),frame(index=c(14,10,15,12,11,13),count=c(6,1,8,3,2,4),trailing=c(16,NA,23,NA,NA,NA))),
    test(list(frame(index=c(-1,-2,-3),count=c(3,1,3))),frame(index=c(-1,-2,-3),count=c(3,1,3),trailing=rep(NA_real_,3))),
    test(list(frame(index=integer(),count=numeric())),frame(index=integer(),count=numeric(),trailing=numeric()))),
  `r-new-per-unit` = list(
    test(list(frame(unit=c('b','a','a','a','b','a','c','a'),period=c(4,4,1,1,6,3,10,5),count=c(7,8,2,3,6,4,9,1))),frame(unit=c('a','a','a','b'),period=c(3,4,5,6),total=c(9,12,13,13))),
    test(list(frame(unit=c('z','z','a'),period=c(5,6,7),count=c(1,2,9))),frame(unit=character(),period=integer(),total=numeric())),
    test(list(frame(unit=character(),period=integer(),count=numeric())),frame(unit=character(),period=integer(),total=numeric())))
))
