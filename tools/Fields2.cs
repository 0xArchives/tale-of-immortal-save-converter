using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using Mono.Cecil;

class Fields2
{
    static StreamWriter w;
    static HashSet<string> seen = new HashSet<string>();

    static void Walk(TypeDefinition t, string prefix)
    {
        if (t.Name == "<Module>") return;
        string full = prefix == null ? t.Name : prefix + "+" + t.Name;
        if (!seen.Add(full)) return;
        w.Write("TYPE\t" + full + "\t" + (t.BaseType != null ? t.BaseType.FullName : "") + "\n");
        foreach (FieldDefinition f in t.Fields)
        {
            StringBuilder attrs = new StringBuilder();
            foreach (CustomAttribute ca in f.CustomAttributes)
                attrs.Append(ca.AttributeType.Name).Append(';');
            w.Write("FIELD\t" + full + "\t" + f.Name + "\t" + f.FieldType.FullName
                    + "\t" + (f.IsStatic ? "S" : "")
                    + (f.IsNotSerialized ? "N" : "")
                    + (f.IsPublic ? "P" : "")
                    + "\t" + attrs.ToString() + "\n");
        }
        foreach (TypeDefinition n in t.NestedTypes)
            Walk(n, full);
    }

    static void Main(string[] args)
    {
        AssemblyDefinition asm = AssemblyDefinition.ReadAssembly(args[0]);
        w = new StreamWriter(args[1], false, new UTF8Encoding(false));
        foreach (TypeDefinition t in asm.MainModule.Types)
            Walk(t, null);
        w.Close();
        Console.WriteLine("types=" + seen.Count);
    }
}
