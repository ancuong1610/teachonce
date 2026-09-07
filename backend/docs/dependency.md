### Poetry 

**What is Poetry ?**  
Poetry is a dependency management and packaging tool.  

**What problems does it solve?**  
Traditionally you'd juggle multiple tools: pip to install packages, virtualenv for isolated environments, requirements.txt to list dependencies, and setup.py for packaging. Poetry combines all of that into a single tool.  

**How to install Poetry?**  

Install via Scoop : 

```bash
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
Invoke-RestMethod -Uri https://get.scoop.sh | Invoke-Expression
```  

```bash
scoop install pipx
```

```commandline
pipx install poetry
```

