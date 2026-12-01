# Build the Phase 2 report: make   (needs pdflatex from TeX Live)
PDF = ../TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf

all: $(PDF)

$(PDF): report.tex
	pdflatex -interaction=nonstopmode -halt-on-error report.tex
	pdflatex -interaction=nonstopmode -halt-on-error report.tex
	cp report.pdf $(PDF)

clean:
	rm -f report.aux report.log report.out report.pdf

.PHONY: all clean
