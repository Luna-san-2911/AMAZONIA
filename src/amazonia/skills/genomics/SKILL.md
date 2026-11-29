---
name: genomics
description: Genome assembly, variant analysis, structural genomics, pangenomes and genotype interpretation.
---
Choose methods based on the actual organism, reference quality, ploidy,
sequencing technologies, experimental design and biological question. Do not
assume that plant, human and animal genomes require different reasoning
approaches: transfer methods after testing their assumptions.

Genome assembly: inspect haplotype labels, structural uncertainty, physical
HiFi molecule support, Hi-C contacts, homology, read coverage and independent
QC. In polyploids, preserve phase and distinguish homologs from alleles.
Do not treat unsupported sequence junctions as validated.

Variants: distinguish VCF records, alternate alleles, multi-allelic site
expansions and genotype matrix columns. Record filtering, sample inclusion,
missingness, allele dosage, ploidy, reference and variant normalization.
Retain exact reference and variant pipeline versions.

Genomic experiments should produce immutable input manifests, software
versions, commands, random seeds and per-step scientific acceptance evidence.
Never silently revise a breeding equation, trained model or approved biological
interpretation to improve a numerical benchmark.
