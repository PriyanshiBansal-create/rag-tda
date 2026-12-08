"""Generate a small, realistic Operating Systems course in sample_data/ (PPTX + PDF + past paper).

    python scripts/make_sample_data.py
"""
from __future__ import annotations

from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "sample_data"

UNIT1 = [
    ("Unit 1: Process Management", ["Operating Systems (CSE 3101)", "Lecture 1-4"]),
    ("What is a Process?", [
        "A process is a program in execution; a program is a passive entity stored on disk, while a process is active.",
        "A process includes the program counter, CPU registers, a stack, a data section and a heap.",
        "Several processes may be associated with the same program, for example multiple users running a browser."]),
    ("Process States", [
        "New: the process is being created.",
        "Ready: the process is waiting to be assigned to a processor.",
        "Running: instructions are being executed.",
        "Waiting (Blocked): the process waits for some event such as I/O completion.",
        "Terminated: the process has finished execution.",
        "Only one process can be running on any processor core at any instant."]),
    ("Process Control Block (PCB)", [
        "The operating system represents each process by a Process Control Block.",
        "The PCB stores the process state, program counter, CPU registers, CPU-scheduling information, "
        "memory-management information, accounting information and I/O status information.",
        "The PCB is saved and restored during a context switch."]),
    ("Context Switch", [
        "A context switch saves the state of the current process into its PCB and loads the saved state of the next process.",
        "Context-switch time is pure overhead because the system does no useful work while switching.",
        "Its speed depends on hardware support, such as multiple register sets."]),
    ("CPU Scheduling Criteria", [
        "CPU utilization and throughput should be maximized.",
        "Turnaround time is the interval from submission of a process to its completion.",
        "Waiting time is the total time a process spends in the ready queue.",
        "Response time is the time from submission until the first response is produced."]),
    ("First-Come, First-Served (FCFS)", [
        "FCFS allocates the CPU to processes in the order they request it, using a FIFO queue.",
        "FCFS is non-preemptive.",
        "It suffers from the convoy effect: short processes wait behind one long CPU-bound process, increasing average waiting time."]),
    ("Shortest-Job-First (SJF)", [
        "SJF assigns the CPU to the process with the smallest next CPU burst.",
        "SJF is provably optimal: it gives the minimum average waiting time for a given set of processes.",
        "The difficulty is knowing the length of the next CPU burst; it is predicted using exponential averaging.",
        "The preemptive version is called Shortest-Remaining-Time-First (SRTF)."]),
    ("Round Robin (RR)", [
        "Round Robin gives each process a small unit of CPU time called a time quantum, typically 10 to 100 milliseconds.",
        "After the quantum expires the process is preempted and added to the tail of the ready queue.",
        "If the quantum is very large RR behaves like FCFS; if it is very small the context-switch overhead dominates.",
        "RR is designed for time-sharing systems and gives good response time."]),
    ("Priority Scheduling and Starvation", [
        "Priority scheduling allocates the CPU to the process with the highest priority.",
        "A major problem is starvation (indefinite blocking): low-priority processes may never execute.",
        "The solution is aging: gradually increasing the priority of processes that wait for a long time."]),
    ("Thank You", ["Questions?"]),
]

UNIT2 = [
    ("Unit 2: Memory Management", ["Operating Systems (CSE 3101)"]),
    ("Paging", [
        "Paging permits the physical address space of a process to be non-contiguous.",
        "Physical memory is divided into fixed-sized blocks called frames; logical memory is divided into blocks of the same size called pages.",
        "Paging eliminates external fragmentation but may cause internal fragmentation in the last page.",
        "A logical address is divided into a page number p and a page offset d; the page table maps p to a frame number."]),
    ("Translation Look-aside Buffer (TLB)", [
        "The TLB is a small, fast associative cache of page-table entries.",
        "On a TLB hit the frame number is available immediately; on a TLB miss the page table in memory must be consulted.",
        "Effective access time EAT = h x (TLB time + memory time) + (1 - h) x (TLB time + 2 x memory time), where h is the hit ratio."]),
    ("Segmentation", [
        "Segmentation supports the user view of memory: a program is a collection of segments such as code, stack and heap.",
        "A logical address is a pair <segment-number, offset>; the segment table stores a base and a limit for each segment.",
        "Segmentation can suffer from external fragmentation."]),
    ("Virtual Memory and Demand Paging", [
        "Virtual memory separates logical memory from physical memory, allowing programs larger than physical memory to run.",
        "With demand paging a page is loaded into memory only when it is referenced.",
        "Referencing a page that is not in memory causes a page fault, which the OS handles by loading the page from disk."]),
    ("Page Replacement: FIFO", [
        "FIFO replaces the page that has been in memory the longest.",
        "FIFO can suffer from Belady's anomaly: increasing the number of frames can increase the number of page faults."]),
    ("Page Replacement: Optimal and LRU", [
        "The optimal algorithm (OPT) replaces the page that will not be used for the longest period of time; it has the lowest fault rate but needs future knowledge.",
        "LRU replaces the page that has not been used for the longest period of time and approximates OPT using the past.",
        "LRU and OPT are stack algorithms and do not suffer from Belady's anomaly.",
        "LRU can be implemented with counters or a stack of page numbers."]),
    ("Thrashing", [
        "Thrashing occurs when a process spends more time paging than executing.",
        "It happens when the degree of multiprogramming is too high and processes do not have enough frames for their working sets.",
        "The working-set model and page-fault-frequency control are used to prevent thrashing."]),
]

PAST_PAPER = """SAMPLE PAPER (synthetic) — END SEMESTER EXAMINATION, NOVEMBER 2024
OPERATING SYSTEMS (CSE 3101)        Time: 3 Hours      Max Marks: 50

1a. Define a process. Draw and explain the process state transition diagram. [5 marks]
1b. What information is stored in a Process Control Block? [3 marks]
2a. Explain the convoy effect in FCFS scheduling with an example. [4 marks]
2b. Five processes arrive at time 0 with bursts 10, 1, 2, 1 and 5 ms. Compute average waiting time for SJF and Round Robin with quantum 1 ms. [6 marks]
3a. Explain priority scheduling. How does aging solve starvation? [4 marks]
4a. Explain paging with a neat diagram. How does paging avoid external fragmentation? [5 marks]
4b. With a TLB hit ratio of 80%, TLB access 20 ns and memory access 100 ns, compute the effective access time. [3 marks]
5a. For the reference string 7 0 1 2 0 3 0 4 2 3 0 3 2 with 3 frames, find page faults using FIFO and LRU. [6 marks]
5b. What is thrashing? How can it be prevented? [4 marks]
"""


def make_pptx(path: Path) -> None:
    from pptx import Presentation

    prs = Presentation()
    for title, bullets in UNIT1:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = bullets[0]
        for b in bullets[1:]:
            body.add_paragraph().text = b
    prs.save(path)


def make_pdf(path: Path) -> None:
    import pymupdf

    doc = pymupdf.open()
    for i, (title, bullets) in enumerate(UNIT2, start=1):
        page = doc.new_page(width=960, height=540)  # 16:9 slide
        page.insert_text((50, 70), title, fontsize=30)
        y = 130
        for b in bullets:
            rect = pymupdf.Rect(60, y, 900, y + 70)
            page.insert_textbox(rect, "- " + b, fontsize=16)
            y += 75
        page.insert_text((50, 520), "Dept. of Computer Science & Engineering", fontsize=10)
        page.insert_text((880, 520), str(i), fontsize=10)
    doc.save(path)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    make_pptx(OUT / "OS_Unit1_Process_Management.pptx")
    make_pdf(OUT / "OS_Unit2_Memory_Management.pdf")
    (OUT / "OS_PastPaper_EndSem_2024.txt").write_text(PAST_PAPER, encoding="utf-8")
    print("Sample data written to", OUT)
