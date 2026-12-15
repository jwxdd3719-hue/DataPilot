# Six original 2026-11-18 R tasks (r-latest, r-join, r-pairs, r-roll, r-center, r-lm), byte-for-byte from
# the archived batch fixtures. Task keys are the registry case ids. ASCII-only, see judge.R header.
empty_date <- as.Date(character())
d <- function(s) as.Date(s)
frame <- function(...) data.frame(..., stringsAsFactors = FALSE)
test <- function(args, expected) list(args = args, expected = expected)
empty_latest <- frame(id = character(), day = empty_date, score = numeric())
empty_pairs <- frame(id = character(), subject = character(), diff = numeric())
empty_roll <- frame(day = empty_date, total = numeric())
empty_lm <- frame(group = character(), n = integer(), slope = numeric())
fixture <- list(
  `r-latest` = list(
    test(list(frame(id=c('b','a','a','a','b','','c',NA,'b'),day=d(c('2024-03-01','2024-02-28','2024-02-29','2024-02-29','2024-03-03','2024-03-03',NA,'2024-03-01','2024-03-03')),score=c(1,2,3,4,NA,4,9,7,NA))),
         frame(id=c('a','b'),day=d(c('2024-02-29','2024-03-01')),score=c(4,1))),
    test(list(frame(id=c('b','a','a'),day=d(c('2023-01-02','2023-01-02','2023-01-01')),score=c(9,8,7))),frame(id=c('a','b'),day=d(rep('2023-01-02',2)),score=c(8,9))),
    test(list(frame(id='a',day=d('2023-01-01'),score=NA_real_)),empty_latest)),
  `r-join` = list(
    test(list(frame(id=c('B','A','C','D')),frame(id=c('A','B','A','C','Z','C'),amount=c(1,NA,2,NA,50,5))),frame(id=c('B','A','C','D'),n_orders=c(1,2,2,0),total=c(NA,3,5,0))),
    test(list(frame(id=c('z','x')),frame(id=character(),amount=numeric())),frame(id=c('z','x'),n_orders=c(0,0),total=c(0,0))),
    test(list(frame(id=character()),frame(id='A',amount=5)),frame(id=character(),n_orders=integer(),total=numeric()))),
  `r-pairs` = list(
    test(list(frame(id=c('b','a','c'),pre_math=c(1,1,NA),post_math=c(2,4,5),pre_read=c(8,NA,NA),post_read=c(6,5,NA))),frame(id=c('a','b','b'),subject=c('math','math','read'),diff=c(3,1,-2))),
    test(list(frame(id='x',pre_math=1,post_math=NA_real_,pre_read=NA_real_,post_read=1)),empty_pairs),
    test(list(frame(id=c('x','y'),pre_math=c(3,0),post_math=c(3,2),pre_read=c(7,10),post_read=c(8,0))),frame(id=c('x','x','y','y'),subject=c('math','read','math','read'),diff=c(0,1,2,-10)))),
  `r-roll` = list(
    test(list(frame(day=d(c('2024-03-03','2024-02-25','2024-02-27','2024-02-25','2024-03-01')),amount=c(10,4,1,2,7))),frame(day=d(c('2024-03-02','2024-03-03')),total=c(14,18))),
    test(list(frame(day=d(c('2024-02-01','2024-02-06')),amount=c(5,3))),empty_roll),
    test(list(frame(day=empty_date,amount=numeric())),empty_roll)),
  `r-center` = list(
    test(list(frame(group=c('b','a','b','b','c','a','d','d','e'),value=c(1,3,NA,3,Inf,3,2,NaN,-Inf))),frame(group=c('b','a','b','b','c','a','d','d','e'),value=c(1,3,NA,3,Inf,3,2,NaN,-Inf),z=c(-sqrt(.5),NA,NA,sqrt(.5),NA,NA,NA,NA,NA))),
    test(list(frame(group=c('a','b','a','a','b'),value=c(0,2,1,2,4))),frame(group=c('a','b','a','a','b'),value=c(0,2,1,2,4),z=c(-1,-sqrt(.5),0,1,sqrt(.5)))),
    test(list(frame(group=character(),value=numeric())),frame(group=character(),value=numeric(),z=numeric()))),
  `r-lm` = list(
    test(list(frame(group=c('b','a','a','a','a','b','c','d','a'),x=c(2,0,1,2,Inf,2,NA,8,5),y=c(1,1,3,5,6,8,5,4,NaN))),frame(group=c('a','b','c','d'),n=c(3,2,0,1),slope=c(2,NA,NA,NA))),
    test(list(frame(group=c('z','z','a','a','a'),x=c(2,1,3,5,6),y=c(0,4,9,9,-Inf))),frame(group=c('a','z'),n=c(2,2),slope=c(0,-4))),
    test(list(frame(group=character(),x=numeric(),y=numeric())),empty_lm))
)
