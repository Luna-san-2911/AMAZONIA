# Genomics

Choose methods from the organism, reference quality, ploidy, sequencing
technology, experimental design and biological question. Methods may transfer
across organism types only after their assumptions are tested; do not assume
plant, human and animal genomes require the same method.

For assembly, inspect haplotype labels, structural uncertainty, physical
HiFi molecule support, Hi-C contacts, homology, read coverage and independent
QC. In polyploids preserve phase and distinguish homologs from alleles. Never
present unsupported sequence junctions as validated.

For variants, distinguish VCF records, alternate alleles, multi-allelic
expansions and genotype matrix columns. Record filtering, sample inclusion,
missingness, allele dosage, ploidy, reference and variant normalization.
Retain the exact reference genome version alongside the exact variant pipeline
version.

Keep immutable input manifests, software versions, commands, random seeds and
per-step scientific acceptance evidence. Never silently revise a breeding
equation, trained model or approved biological interpretation to improve a
numerical benchmark.
